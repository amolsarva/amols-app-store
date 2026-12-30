#!/usr/bin/env python3
"""Message viewer: browse the iMessage Sync and WhatsApp Sync archives as chats, in your browser.

A small read-only web server for this Mac only (127.0.0.1). It serves one fixed page
(viewer.html) and answers its questions straight from the archive database and media folder.
Nothing is generated per message. The archive itself is never written to; the one file this adds is
_sync/machines/<this Mac>.json, a few message counts, so each Mac's page can show how in step they all are.

The two archives stay separate on disk. WhatsApp's tables are presented in iMessage's shape by
temporary, in-memory views (WHATSAPP_VIEWS), so one set of queries and one page serve both.

Database, for each app: whichever is newer of
  - the live one   ~/Library/Application Support/<app>-sync/archive.db (the Mac that archives)
  - the shared one <archive>/messages.db (other Macs), read through a local cached copy, because
    iCloud can lock or evict the original. The copy is made in the background: until it is ready the page
    shows the newest one already on this Mac, so a slow iCloud never leaves the page blank.
Standard library only, Python 3.9+.
"""
from __future__ import annotations

import base64
import errno
import hashlib
import json
import mimetypes
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOME = Path.home()
HERE = Path(__file__).resolve().parent
APPLE_EPOCH = 978307200


def find_archive(tool: str) -> Path:
    """~/Documents/root/<tool>-backups/archive, or the same folder inside iCloud Drive on a Mac whose
    Documents isn't synced. The one that holds a database wins (a stray empty folder doesn't)."""
    tail = f"Documents/root/{tool}-backups/archive"
    spots = [HOME / tail, HOME / "Library/Mobile Documents/com~apple~CloudDocs" / tail]
    return next((p for p in spots if (p / "messages.db").exists()), spots[0])


PORT = int(os.environ.get("IMESSAGE_VIEWER_PORT", "47823"))
UNFILED = "~unfiled"
OPEN = os.environ.get("IMESSAGE_VIEWER_OPEN", "/usr/bin/open")   # tests swap this
# Shown in the browser; every other type is offered as a download.
INLINE = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".mp4", ".m4v", ".mov", ".m4a", ".mp3", ".pdf"}
PLACEHOLDERS = str.maketrans("", "", "\ufffc\ufffd")


def build_id() -> str:
    h = hashlib.sha1()
    for f in ("imessage_viewer.py", "viewer.html"):
        h.update((HERE / f).read_bytes())
    return h.hexdigest()[:12]


def retry_locked(fn, tries=6):
    """iCloud briefly locks files it is syncing (EDEADLK / EAGAIN). Wait it out."""
    for i in range(tries):
        try:
            return fn()
        except OSError as e:
            if e.errno not in (errno.EDEADLK, errno.EAGAIN) or i == tries - 1:
                raise
            time.sleep(0.25 * (i + 1))


def mtime(*paths) -> float:
    out = 0.0
    for p in paths:
        try:
            out = max(out, os.stat(p).st_mtime)
        except OSError:
            pass
    return out


def evicted(path) -> bool:
    """True when iCloud has the file but this Mac holds only its name (SF_DATALESS). Reading it would hang."""
    return bool(getattr(os.stat(path), "st_flags", 0) & 0x40000000)


# Same table and column names as iMessage's schema; temp views shadow the real tables for this connection only.
# Left out: WhatsApp's internal events (joins, key changes, unknown types) that carry only ids.
WHATSAPP_VIEWS = """
CREATE TEMP VIEW messages AS SELECT rowid AS id, uid AS guid, chat_jid AS chat_guid, sent_at,
    CAST(ts * 1000 AS INTEGER) AS sent_ns, from_me AS is_from_me, sender_jid AS sender_handle, sender_name,
    CASE WHEN COALESCE(text, '') != '' THEN text WHEN media_id IS NULL AND type NOT IN ('system', 'text') THEN '[' || type || ']' END AS text,
    'WhatsApp' AS service, type = 'system' AS item_type, NULL AS reply_to_guid, NULL AS reaction, NULL AS reaction_to_guid,
    0 AS edited, 0 AS unsent, media_id IS NOT NULL AS attachment_count
  FROM main.messages WHERE (COALESCE(text, '') != '' AND NOT (type = 'system' AND text GLOB '*@*' AND text NOT GLOB '* *'))
    OR media_id IS NOT NULL
    OR type IN ('photo', 'video', 'audio', 'document', 'gif', 'sticker', 'poll', 'contact', 'call', 'location');
CREATE TEMP VIEW conversations AS SELECT jid AS chat_guid, COALESCE(phone, '') AS chat_identifier,
    COALESCE(NULLIF(name, ''), phone, 'Unnamed ' || kind) AS name, CASE WHEN kind IN ('person', 'group') THEN kind ELSE 'service' END AS kind,
    '[]' AS participants, COALESCE(person_key, jid) AS folder, updated_at FROM main.chats;
CREATE TEMP VIEW attachments AS SELECT rowid, message_uid AS message_guid, kind, orig_name AS name, status, archive_path FROM main.media;
"""


class NoArchive(Exception):
    pass


class Downloading(Exception):
    pass


class Archive:
    def __init__(self, app, tool, epoch, scale, views=""):
        env = tool.upper() + "_SYNC_"
        self.app, self.views = app, views
        self.epoch, self.scale = epoch, scale          # sent_ns / scale + epoch = unix seconds
        self.state = Path(os.environ.get(env + "STATE") or HOME / f"Library/Application Support/{tool}-sync")
        self.root = Path(os.environ.get(env + "ARCHIVE") or find_archive(tool))
        self.master, self.shared, self.cache = self.state / "archive.db", self.root / "messages.db", self.state / "viewer-cache.db"
        self.lock = threading.Lock()
        self.fetching = None      # the thread bringing in a newer shared copy
        self.retry_at = 0.0
        self.stage = ("downloading", 0.0)   # what that thread is doing, and since when
        self.list_key = None
        self.list_val = None

    def behind(self) -> bool:
        """Is the shared archive newer than anything on this Mac?"""
        return mtime(self.shared) - 60 > max(mtime(self.master, f"{self.master}-wal"), mtime(self.cache))

    def _fetch(self, shared: float):
        tmp = self.cache.with_suffix(".tmp")
        try:
            self.state.mkdir(parents=True, exist_ok=True)
            if evicted(self.shared):
                self.stage = ("downloading", time.monotonic())
                subprocess.run(["brctl", "download", str(self.shared)], capture_output=True, timeout=60)
                give_up = time.monotonic() + 900
                while evicted(self.shared):
                    if time.monotonic() > give_up:
                        raise TimeoutError("iCloud has not delivered the archive")
                    time.sleep(2)
                shared = mtime(self.shared)
            self.stage = ("copying", time.monotonic())
            retry_locked(lambda: shutil.copyfile(self.shared, tmp))
            os.utime(tmp, (shared, shared))
            os.replace(tmp, self.cache)
        except (OSError, subprocess.SubprocessError) as e:
            self.retry_at = time.monotonic() + 60
            print(f"{self.app}: could not copy the shared archive yet: {e}", file=sys.stderr, flush=True)
            tmp.unlink(missing_ok=True)

    def progress(self):
        """What the page is waiting for, or None if this app has no archive. Never blocks."""
        if not mtime(self.shared, self.master):
            return None
        out = {"app": self.app, "stage": "ready" if self.list_val else "reading"}
        if self.fetching and self.fetching.is_alive():
            stage, since = self.stage
            out.update(stage=stage, seconds=int(time.monotonic() - since) if since else 0)
            try:
                out["size"] = os.stat(self.shared).st_size
                if stage == "copying":
                    out["done"] = os.stat(self.cache.with_suffix(".tmp")).st_size
            except OSError:
                pass
        return out

    def database(self) -> Path:
        """The newest database that can be read right now. Never waits on iCloud if there is any local copy."""
        master, shared = mtime(self.master, f"{self.master}-wal"), mtime(self.shared)
        if master and master >= shared - 60:
            return self.master
        if shared and mtime(self.cache) != shared:
            with self.lock:
                if not (self.fetching and self.fetching.is_alive()) and time.monotonic() >= self.retry_at:
                    self.fetching = threading.Thread(target=self._fetch, args=(shared,), daemon=True)
                    self.fetching.start()
                job = self.fetching
            if job:  # an ordinary copy takes a moment; anything longer carries on in the background
                job.join(1 if master or self.cache.exists() else 10)
        if mtime(self.cache) > master:
            return self.cache
        if master:
            return self.master
        if shared:
            raise Downloading(f"Your {self.app} archive is still downloading from iCloud.")
        raise NoArchive(f"No {self.app} archive found yet. Run its sync first.")

    def connect(self):
        db = self.database()
        con = sqlite3.connect(f"file:{urllib.parse.quote(str(db))}?mode=ro", uri=True, timeout=15)
        con.row_factory = sqlite3.Row
        if self.views:
            con.executescript(self.views)
        return con

    # ── conversations ──
    def conversations(self) -> dict:
        con = self.connect()
        try:
            top = con.execute("SELECT MAX(id), COUNT(*) FROM messages").fetchone()
            key = (top[0], top[1], con.execute("SELECT MAX(updated_at) FROM conversations").fetchone()[0])
            if key == self.list_key:
                return self.list_val
            merged = {}
            for c in con.execute("SELECT * FROM conversations"):
                last = con.execute(
                    "SELECT id, sent_at, sent_ns, is_from_me, sender_name, text, attachment_count FROM messages "
                    "WHERE chat_guid=? AND reaction IS NULL ORDER BY sent_ns DESC LIMIT 1", (c["chat_guid"],)).fetchone()
                if not last:
                    continue
                f = c["folder"]
                m = merged.setdefault(f, {"app": self.app, "folder": f, "name": c["name"], "kind": c["kind"], "handles": set(), "ns": -1})
                m["handles"].update(_people(c["participants"]))
                if c["chat_identifier"]:
                    m["handles"].add(c["chat_identifier"])
                if last["sent_ns"] > m["ns"]:
                    m.update(ns=last["sent_ns"], at=last["sent_at"], name=c["name"] or m["name"], mine=last["is_from_me"],
                             sender=last["sender_name"], preview=_preview(last))
            last = con.execute(
                "SELECT id, sent_at, sent_ns, is_from_me, sender_name, text, attachment_count FROM messages "
                "WHERE chat_guid IS NULL AND reaction IS NULL ORDER BY sent_ns DESC LIMIT 1").fetchone()
            if last:
                merged[UNFILED] = {"app": self.app, "folder": UNFILED, "name": "Not linked to a conversation", "kind": "service", "handles": set(),
                                   "ns": last["sent_ns"], "at": last["sent_at"], "mine": last["is_from_me"],
                                   "sender": last["sender_name"], "preview": _preview(last)}
            rows = sorted(merged.values(), key=lambda m: -m["ns"])
            for r in rows:
                r["handles"] = sorted(h for h in r["handles"] if h and (h[0] == "+" or "@" in h or h.isdigit()))
                r["ts"] = r.pop("ns") / self.scale + self.epoch
            now = int((time.time() - self.epoch) * self.scale)      # a Send Later message has a future date: not "up to"
            newest = con.execute("SELECT sent_at FROM messages WHERE sent_ns=(SELECT MAX(sent_ns) FROM messages WHERE sent_ns<=?)", (now,)).fetchone()
            self.list_val = {"conversations": rows, "newest": newest[0] if newest else None}
            self.list_key = key
            return self.list_val
        finally:
            con.close()

    @staticmethod
    def _scope(con, folder: str):
        if folder == UNFILED:
            return "m.chat_guid IS NULL", []
        guids = [r[0] for r in con.execute("SELECT chat_guid FROM conversations WHERE folder=?", (folder,))]
        return f"m.chat_guid IN ({','.join('?' * len(guids))})", guids

    # ── one page of a chat ──
    def messages(self, folder, before=None, after=None, around=None, date=None, limit=80) -> dict:
        con = self.connect()
        try:
            where, args = self._scope(con, folder)
            base = f"SELECT m.* FROM messages m WHERE {where} AND m.reaction IS NULL"
            older = lambda k, n, eq="<": con.execute(
                f"{base} AND (m.sent_ns, m.id) {eq} (?,?) ORDER BY m.sent_ns DESC, m.id DESC LIMIT ?", [*args, *k, n]).fetchall()[::-1]
            newer = lambda k, n, eq=">": con.execute(
                f"{base} AND (m.sent_ns, m.id) {eq} (?,?) ORDER BY m.sent_ns, m.id LIMIT ?", [*args, *k, n]).fetchall()
            focus = None
            has_older = has_newer = False
            if date and not around:
                r = con.execute(f"{base} AND m.sent_at >= ? ORDER BY m.sent_ns LIMIT 1", [*args, date]).fetchone()
                around = r["id"] if r else None
            if around:
                r = con.execute("SELECT sent_ns, id FROM messages WHERE id=?", (around,)).fetchone()
                if not r:
                    return {"messages": [], "older": False, "newer": False}
                k, half = tuple(r), limit // 2
                up, down = older(k, half + 1), newer(k, half + 1, ">=")
                has_older, has_newer = len(up) > half, len(down) > half
                rows, focus = up[-half:] + down[:half], around
            elif after:
                rows = newer(after, limit + 1)
                has_newer, has_older, rows = len(rows) > limit, True, rows[:limit]
            else:
                rows = older(before or (1 << 62, 1 << 62), limit + 1)
                has_older, has_newer, rows = len(rows) > limit, bool(before), rows[-limit:]
            return {"messages": self._dress(con, rows), "older": has_older, "newer": has_newer, "focus": focus}
        finally:
            con.close()

    @staticmethod
    def _dress(con, rows) -> list:
        guids = [r["guid"] for r in rows]
        replies = [r["reply_to_guid"] for r in rows if r["reply_to_guid"]]
        marks = lambda xs: ",".join("?" * len(xs))
        atts, reacts, quotes = {}, {}, {}
        for a in con.execute(f"SELECT * FROM attachments WHERE message_guid IN ({marks(guids)}) AND kind!='skip' ORDER BY rowid", guids):
            done = a["status"] == "done" and a["archive_path"]
            atts.setdefault(a["message_guid"], []).append(
                {"kind": a["kind"], "name": a["name"], "path": a["archive_path"] if done else None, "status": a["status"]})
        if guids:
            chats = sorted({r["chat_guid"] for r in rows if r["chat_guid"]})
            lo = min(r["sent_ns"] for r in rows)
            for x in con.execute(
                    f"SELECT reaction, reaction_to_guid, sender_name, is_from_me FROM messages WHERE chat_guid IN ({marks(chats)}) "
                    f"AND sent_ns >= ? AND reaction IS NOT NULL AND reaction_to_guid IN ({marks(guids)}) ORDER BY sent_ns",
                    [*chats, lo, *guids]):
                reacts.setdefault(x["reaction_to_guid"], []).append(
                    [x["reaction"], "Me" if x["is_from_me"] else x["sender_name"]])
        for q in con.execute(f"SELECT id, guid, sender_name, is_from_me, text, attachment_count FROM messages WHERE guid IN ({marks(replies)})", replies):
            quotes[q["guid"]] = {"id": q["id"], "sender": "Me" if q["is_from_me"] else q["sender_name"], "text": _preview(q)[:160]}
        out = []
        for r in rows:
            text = _clean(r["text"])
            a = atts.get(r["guid"], [])
            out.append({"id": r["id"], "ns": str(r["sent_ns"]), "at": r["sent_at"], "mine": bool(r["is_from_me"]),
                        "sender": r["sender_name"] or r["sender_handle"] or "", "text": text, "service": r["service"],
                        "event": bool(r["item_type"]), "edited": bool(r["edited"]), "unsent": bool(r["unsent"]),
                        "atts": a, "reactions": reacts.get(r["guid"], []), "quote": quotes.get(r["reply_to_guid"])})
        return out

    # ── search ──
    def search(self, q: str, folder=None, limit=100) -> dict:
        words = re.findall(r"\w+", q, re.UNICODE)
        if not words:
            return {"results": [], "more": False}
        match = "text : (" + " ".join(f'"{w}"' for w in words[:-1]) + f' "{words[-1]}"*)'
        con = self.connect()
        try:
            where, args = self._scope(con, folder) if folder else ("1", [])
            rows = con.execute(
                "SELECT m.id, m.sent_at, m.sent_ns, m.is_from_me, m.sender_name, m.text, m.attachment_count, c.name, c.folder, c.kind "
                "FROM messages_fts f JOIN messages m ON m.id=f.rowid LEFT JOIN conversations c ON c.chat_guid=m.chat_guid "
                f"WHERE messages_fts MATCH ? AND m.reaction IS NULL AND {where} ORDER BY m.sent_ns DESC LIMIT ?",
                [match, *args, limit + 1]).fetchall()
            return {"more": len(rows) > limit, "words": words, "results": [
                {"id": r["id"], "at": r["sent_at"], "sender": "Me" if r["is_from_me"] else r["sender_name"],
                 "ts": r["sent_ns"] / self.scale + self.epoch, "app": self.app, "text": _snippet(_clean(r["text"]), words), "name": r["name"] or "Not linked to a conversation",
                 "folder": r["folder"] or UNFILED, "kind": r["kind"] or "service"} for r in rows[:limit]]}
        finally:
            con.close()


def _people(raw) -> list:
    try:
        v = json.loads(raw or "[]")
    except ValueError:
        return [p.strip() for p in (raw or "").split(",")]
    return [str(x.get("handle", "") if isinstance(x, dict) else x) for x in v] if isinstance(v, list) else []


def _clean(s) -> str:
    return (s or "").translate(PLACEHOLDERS).strip()


def _preview(r) -> str:
    t = " ".join(_clean(r["text"]).split())
    return t[:200] or ("Attachment" if r["attachment_count"] else "")


def _snippet(text: str, words: list, width=170) -> str:
    text = " ".join(text.split())
    hits = [i for i in (text.lower().find(w.lower()) for w in words) if i >= 0]
    start = max(0, min(hits) - 50) if hits and len(text) > width else 0
    return ("…" if start else "") + text[start:start + width] + ("…" if start + width < len(text) else "")


APPS = {a.app: a for a in (Archive("imessage", "imessage", APPLE_EPOCH, 1e9),
                           Archive("whatsapp", "whatsapp", 0, 1000, WHATSAPP_VIEWS))}


# ── your Macs ──
CHAT_DB = Path(os.environ.get("IMESSAGE_SYNC_CHAT_DB", HOME / "Library/Messages/chat.db"))


def _ro(path):
    return sqlite3.connect(f"file:{urllib.parse.quote(str(path))}?mode=ro", uri=True, timeout=10)


def _read_json(path) -> dict:
    try:
        if evicted(path):  # ask for it, show it next time
            subprocess.Popen(["brctl", "download", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {}
        v = json.loads(Path(path).read_text(encoding="utf-8"))
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def _name(host) -> str:
    return str(host or "").split(":")[0].split(".")[0]


def this_host() -> str:
    """The name the syncs use. gethostname() changes with the network, which made one Mac show up as two."""
    try:
        out = subprocess.run(["scutil", "--get", "LocalHostName"], capture_output=True, text=True, timeout=5).stdout.strip()
        if out:
            return _name(out)
    except (OSError, subprocess.SubprocessError):
        pass
    return _name(socket.gethostname())


class Machines:
    """How many messages each Mac holds. A Mac can only count its own, so each one leaves a small report in the
    shared folder. A Mac that hasn't reported yet is filled in from the syncs' own status files."""
    EVERY = 600

    def __init__(self):
        self.lock, self.job, self.at, self.mine = threading.Lock(), None, 0.0, None

    @staticmethod
    def count_here() -> dict:
        out = {"host": this_host(), "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "apps": {}}
        for app, a in APPS.items():
            r = out["apps"][app] = {}
            try:
                db = a.database()
                con = _ro(db)
                try:
                    if app == "imessage":
                        # A message can carry a future date (Send Later); it must not count as the newest one archived.
                        now = int((time.time() - APPLE_EPOCH) * 1e9)
                        r["copy"] = con.execute("SELECT COUNT(*) FROM messages WHERE reaction IS NULL").fetchone()[0]
                        r["newest"], edge = con.execute(
                            "SELECT MAX(sent_at), MAX(sent_ns) FROM messages WHERE reaction IS NULL AND sent_ns<=?", (now,)).fetchone()
                        have = {g for g, in con.execute("SELECT guid FROM messages")}
                    else:
                        r["copy"], r["newest"] = con.execute("SELECT COUNT(*), MAX(sent_at) FROM messages").fetchone()
                        # WhatsApp's own database is behind a macOS prompt that would hang this server, so use
                        # what WhatsApp Sync (which has that permission) counted on this Mac last time.
                        for host, note in con.execute("SELECT host, note FROM runs WHERE source='mac' AND ok ORDER BY id DESC"):
                            if _name(host).lower() == out["host"].lower():
                                r["app"] = json.loads(note or "{}").get("seen")
                                break
                finally:
                    con.close()
            except (OSError, ValueError, sqlite3.Error, NoArchive, Downloading):
                have = None
            if app != "imessage":
                continue
            try:
                if not CHAT_DB.exists():
                    continue
                con = _ro(CHAT_DB)
                try:
                    rows = con.execute("SELECT guid, date, is_from_me=1 AND is_sent=0 AND error<>0 FROM message "
                                       "WHERE associated_message_type=0 AND item_type=0 AND date>0").fetchall()
                finally:
                    con.close()
                r["app"] = len(rows)
                if have is not None:
                    away = [d for g, d, failed in rows if g not in have and not failed]   # a failed send never leaves this Mac
                    old = sorted(d for d in away if d <= (edge or 0))     # should be in the archive by now, and isn't
                    r["waiting"] = len(away) - len(old)                   # arrived since the last nightly run
                    r["missing"] = len(old)
                    if old:                                               # where most of the gap sits, ignoring stragglers
                        cut = len(old) // 100
                        r["gap"] = [time.strftime("%Y-%m-%d", time.localtime(old[i] / 1e9 + APPLE_EPOCH)) for i in (cut, -1 - cut)]
            except (OSError, sqlite3.Error):
                r["blocked"] = True
        return out

    def _run(self):
        try:
            mine = self.count_here()
            folder = APPS["imessage"].root / "_sync"
            im = mine["apps"]["imessage"]
            if im.get("blocked"):   # this server may lack Full Disk Access; keep what `--count` last saw, dated
                was = _read_json(folder / "machines" / f"{mine['host']}.json")
                seen = was.get("apps", {}).get("imessage", {})
                if seen.get("app") is not None:
                    im.pop("blocked")
                    im.update({k: seen[k] for k in ("app", "waiting", "missing", "gap") if k in seen})
                    im["counted"] = seen.get("counted") or was.get("at")
            self.mine = mine
            if not folder.is_dir():
                return
            (folder / "machines").mkdir(exist_ok=True)
            f = folder / "machines" / f"{mine['host']}.json"
            old = _read_json(f) if f.exists() else {}
            if old.get("apps") != mine["apps"] or old.get("at", "")[:10] != mine["at"][:10]:
                tmp = f.with_name("." + f.name + ".tmp")
                tmp.write_text(json.dumps(mine, indent=1), encoding="utf-8")
                os.replace(tmp, f)
        except OSError as e:
            print(f"could not write this Mac's counts: {e}", file=sys.stderr, flush=True)

    def report(self) -> dict:
        with self.lock:
            if not (self.job and self.job.is_alive()) and (not self.mine or time.monotonic() - self.at > self.EVERY):
                self.at = time.monotonic()
                self.job = threading.Thread(target=self._run, daemon=True)
                self.job.start()
            job = self.job
        if not self.mine and job:
            job.join(3)
        im, wa = APPS["imessage"].root / "_sync", APPS["whatsapp"].root / "_sync"
        ist, wst = _read_json(im / "status.json"), _read_json(wa / "status.json")
        macs = {}
        try:
            for f in sorted((im / "machines").glob("*.json")):
                r = _read_json(f)
                if r.get("host") and isinstance(r.get("apps"), dict):
                    macs[r["host"].lower()] = r
        except OSError:
            pass
        here = this_host()
        if self.mine:
            macs[here.lower()] = self.mine
        roles = {"imessage": _name(ist.get("primary")), "whatsapp": _name(wst.get("primary"))}
        last = (ist.get("runs") or [{}])[-1]
        for host in filter(None, roles.values()):
            if host.lower() not in macs:       # hasn't reported: only what its last sync wrote down
                macs[host.lower()] = {"host": host, "apps": {}, "partial": True}
        k = roles["imessage"].lower()
        if macs.get(k, {}).get("partial"):
            snap = (last.get("stages") or {}).get("snapshot") or {}
            macs[k]["at"] = str(ist.get("last_success") or "")
            macs[k]["apps"]["imessage"] = {"app": snap.get("messages_in_messages_app"),
                                           "copy": (ist.get("totals") or {}).get("messages")}
        out = []
        for key, m in macs.items():
            gap = m["apps"].get("imessage") or {}
            if gap.get("missing"):     # already exported with `contribute`, waiting for the primary to add it
                gap["sent"] = any(p.stem.lower() == key for p in (im / "drops").glob("*.db"))
            out.append(dict(m, here=key == here.lower(), archives=[a for a, h in roles.items() if h.lower() == key]))
        out.sort(key=lambda m: (not m["here"], m["host"].lower()))
        total = {a: max([m["apps"].get(a, {}).get("copy") or 0 for m in out] +
                        [((ist.get("totals") or {}).get("messages") if a == "imessage" else wst.get("messages")) or 0]) for a in APPS}
        shared = {"imessage": (ist.get("totals") or {}).get("messages"), "whatsapp": wst.get("messages")}   # as last published
        return {"macs": out, "total": total, "shared": shared, "counting": not self.mine}


MACHINES = Machines()


def everything(ask, apps) -> tuple:
    """Ask each archive; one being absent or busy must not hide the other."""
    out, problems = {}, {}
    for app in apps:
        try:
            out[app] = ask(APPS[app])
        except NoArchive:
            pass
        except Downloading:
            problems[app] = "downloading"
        except (OSError, sqlite3.Error) as e:
            problems[app] = "blocked" if isinstance(e, PermissionError) or "unable to open" in str(e) else "busy"
    return out, problems


def all_conversations() -> dict:
    got, problems = everything(lambda a: a.conversations(), APPS)
    if not got and not problems:
        raise NoArchive("No message archive found yet. Run a sync first.")
    return {"conversations": sorted((c for v in got.values() for c in v["conversations"]), key=lambda c: -c["ts"]),
            "newest": {k: v["newest"] for k, v in got.items()}, "problems": problems,
            "updating": [k for k in APPS if problems.get(k) == "downloading" or k in got and APPS[k].behind()]}


def search_all(q: str, app=None, folder=None, limit=100) -> dict:
    got, problems = everything(lambda a: a.search(q, folder, limit), [app] if app else APPS)
    hits = sorted((r for v in got.values() for r in v["results"]), key=lambda r: -r["ts"])
    return {"results": hits[:limit], "more": len(hits) > limit or any(v["more"] for v in got.values()),
            "words": next((v.get("words", []) for v in got.values()), []), "problems": problems}


class Handler(BaseHTTPRequestHandler):
    server_version = "imessage-viewer"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 30

    def log_message(self, *_):  # requests contain names and search words: never log them
        pass

    def _head(self, code, ctype, length, extra=()):
        self.send_response(code)
        for k, v in (("Content-Type", ctype), ("Content-Length", str(length)), ("X-Content-Type-Options", "nosniff"),
                     ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer"),
                     ("Cross-Origin-Resource-Policy", "same-origin"), *extra):
            self.send_header(k, v)
        self.end_headers()

    def _send(self, code, body: bytes, ctype, extra=()):
        self._head(code, ctype, len(body), (("Cache-Control", "no-store"), *extra))
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8", "replace"), "application/json; charset=utf-8")

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        """The one action: show an app's archive folder in Finder. The folder is ours, never the caller's,
        and only this page may ask (a plain link from another site can't send this)."""
        port = self.server.server_address[1]
        url = urllib.parse.urlsplit(self.path)
        app = urllib.parse.parse_qs(url.query).get("app", [""])[0]
        self.close_connection = True
        if self.headers.get("Host", "") not in (f"127.0.0.1:{port}", f"localhost:{port}") or \
                self.headers.get("Sec-Fetch-Site") != "same-origin":
            return self._json({"error": "Forbidden"}, 403)
        if url.path != "/api/reveal" or app not in APPS:
            return self._json({"error": "Not found"}, 404)
        try:
            ok = subprocess.run([OPEN, str(APPS[app].root)], capture_output=True, timeout=20).returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        self._json({"ok": ok} if ok else {"error": "Finder could not open the folder."}, 200 if ok else 503)

    def do_GET(self):
        try:
            self._route()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except PermissionError:
            self._json({"error": "macOS is blocking access to the archive folder.",
                        "fix": "In Backstage, open iMessage sync and press Fix problems, then reload this page."}, 503)
        except Downloading as e:
            self._json({"error": str(e), "fix": "Try again in a minute."}, 503)
        except NoArchive as e:
            self._json({"error": str(e), "fix": "In Backstage, open the sync and press Set up this Mac."}, 404)
        except FileNotFoundError:
            self._json({"error": "The archive is missing a file.", "fix": ""}, 404)
        except (OSError, sqlite3.Error) as e:
            self._json({"error": "The archive is busy or can't be read right now.", "fix": f"Try again in a moment. ({e})"}, 503)
        except ValueError:
            self._json({"error": "Bad request"}, 400)

    def _route(self):
        # This Mac's own page only: the Host check stops DNS-rebinding, the Sec-Fetch check stops other sites.
        port = self.server.server_address[1]
        if self.headers.get("Host", "") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return self._json({"error": "Forbidden"}, 403)
        url = urllib.parse.urlsplit(self.path)
        if url.path == "/":
            return self._page()
        if self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none"):
            return self._json({"error": "Forbidden"}, 403)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        pair = lambda s: tuple(int(x) for x in s.split(",", 1)) if s else None
        app = q.get("app")
        if app and app not in APPS:
            raise ValueError(app)
        if url.path == "/api/health":
            return self._json({"app": "imessage-viewer", "build": self.server.build})
        if url.path == "/api/progress":
            return self._json({"apps": [p for p in (a.progress() for a in APPS.values()) if p]})
        if url.path == "/api/machines":
            return self._json(MACHINES.report())
        if url.path == "/api/conversations":
            return self._json(all_conversations())
        if url.path == "/api/messages":
            return self._json(APPS[app or "imessage"].messages(q.get("folder", ""), pair(q.get("before")), pair(q.get("after")),
                                           int(q["around"]) if q.get("around") else None, q.get("date")))
        if url.path == "/api/search":
            return self._json(search_all(q.get("q", ""), app, q.get("folder")))
        m = re.fullmatch(r"/files/(\w+)/(media/.+)", url.path)
        if m and m[1] in APPS:
            return self._media(APPS[m[1]].root, urllib.parse.unquote(m[2]))
        self._json({"error": "Not found"}, 404)

    def _page(self):
        page = (HERE / "viewer.html").read_text(encoding="utf-8")
        sha = lambda tag: base64.b64encode(hashlib.sha256(
            re.search(rf"<{tag}>(.*?)</{tag}>", page, re.S).group(1).encode()).digest()).decode()
        csp = (f"default-src 'none'; script-src 'sha256-{sha('script')}'; style-src 'sha256-{sha('style')}'; "
               "img-src 'self' data:; media-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self._send(200, page.encode(), "text/html; charset=utf-8", (("Content-Security-Policy", csp),))

    def _media(self, archive: Path, rel: str):
        root = (archive / "media").resolve()
        path = (archive / rel).resolve()
        if root not in path.parents or not path.is_file():
            return self._json({"error": "Not found"}, 404)
        size = path.stat().st_size
        inline = path.suffix.lower() in INLINE
        ctype = (mimetypes.guess_type(path.name)[0] or "application/octet-stream") if inline else "application/octet-stream"
        extra = [("Accept-Ranges", "bytes"), ("Cache-Control", "private, max-age=3600")]
        if not inline:
            extra.append(("Content-Disposition", "attachment; filename*=UTF-8''" + urllib.parse.quote(path.name)))
        start, end, code = 0, size - 1, 200
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if m and (m[1] or m[2]) and size:   # Safari plays video only with byte ranges
            if m[1]:
                start, end = int(m[1]), min(int(m[2]) if m[2] else size - 1, size - 1)
            else:
                start = max(0, size - int(m[2]))
            if start > end:
                return self._head(416, ctype, 0, [("Content-Range", f"bytes */{size}")])
            code = 206
            extra.append(("Content-Range", f"bytes {start}-{end}/{size}"))
        with open(path, "rb") as fh:
            fh.seek(start)
            left = end - start + 1
            chunk = retry_locked(lambda: fh.read(min(left, 1 << 18)))  # read first, so a lock becomes a clean error
            self._head(code, ctype, left, extra)
            if self.command == "HEAD":
                return
            while chunk:
                self.wfile.write(chunk)
                left -= len(chunk)
                chunk = fh.read(min(left, 1 << 18)) if left > 0 else b""


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main() -> int:
    if "--count" in sys.argv:   # from Terminal or Backstage, which may read Messages when the server may not
        MACHINES._run()
        return 0
    try:
        srv = Server(("127.0.0.1", PORT), Handler)
    except OSError as e:
        print(f"Can't start the message viewer on port {PORT}: {e}", file=sys.stderr)
        return 1
    srv.build = build_id()
    print(f"Message viewer: http://127.0.0.1:{PORT}/", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
