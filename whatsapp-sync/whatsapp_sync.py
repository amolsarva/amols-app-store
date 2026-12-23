#!/usr/bin/env python3
"""WhatsApp Sync: turn WhatsApp history into a folder people and AIs can read.

Sources (all feed the same never-forget archive, deduplicated by WhatsApp's message id):

  A. mac      The WhatsApp app on this Mac (read-only copy of ChatStorage.sqlite + media).
              Only holds what the phone synced to this linked device, but grows every run.
  B. iphone   A Finder/iTunes (or idevicebackup2) backup of the iPhone. The phone holds the FULL
              history; the backup contains the same ChatStorage.sqlite. Encrypted backups need the
              backup password and the optional iphone_backup_decrypt package (run.sh setup).
  C. web      A linked-device session (web/history.mjs, Baileys) that asks the phone for a full
              history sync and writes JSONL; this imports that JSONL.
  D. export   "Export chat" files from the phone (.zip or _chat.txt), any locale.

Everything goes into a local SQLite master (~/Library/Application Support/whatsapp-sync/archive.db),
then rendered into the shared archive folder (Markdown per person per month, per day, INDEX.md,
media by type, messages.db with full-text search).

Two Macs: each Mac publishes what it extracted to archive/_sync/drops/<mac>.db; the primary Mac
merges every drop and renders. Python 3.9+ standard library only.
"""
import argparse
import datetime as dt
import getpass
import gzip
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
STATE = os.path.join(HOME, "Library", "Application Support", "whatsapp-sync")
MASTER = os.path.join(STATE, "archive.db")
WA_GROUP = os.path.join(HOME, "Library", "Group Containers", "group.net.whatsapp.WhatsApp.shared")
MOBILESYNC = os.path.join(HOME, "Library", "Application Support", "MobileSync", "Backup")
WA_DOMAIN = "AppDomainGroup-group.net.whatsapp.WhatsApp.shared"
APPLE_EPOCH = 978307200  # 2001-01-01 in unix seconds


def default_archive():
    env = os.environ.get("WHATSAPP_SYNC_ARCHIVE")
    if env:
        return os.path.expanduser(env)
    repo = HERE
    marker = os.path.join(HERE, ".repo")  # the launchd copy remembers where the repo is
    if os.path.isfile(marker):
        try:
            repo = open(marker).read().strip() or HERE
        except OSError:
            pass
    # mac-scripts/whatsapp-sync -> root/whatsapp-backups/archive
    return os.path.normpath(os.path.join(repo, "..", "..", "whatsapp-backups", "archive"))


ARCHIVE = default_archive()


def host_id():
    try:
        out = subprocess.run(["scutil", "--get", "LocalHostName"], capture_output=True, text=True, timeout=5)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except Exception:
        pass
    return socket.gethostname().split(".")[0] or "mac"


def now_iso():
    return dt.datetime.now().replace(microsecond=0).isoformat()


def log(msg):
    print("%s %s" % (dt.datetime.now().strftime("%H:%M:%S"), msg), flush=True)


# ─────────────────────────────── master database ───────────────────────────────

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
  jid TEXT PRIMARY KEY,           -- WhatsApp chat id (…@s.whatsapp.net, …@lid, …@g.us, or export:<name>)
  kind TEXT,                      -- person | group | broadcast | status | other
  name TEXT,
  phone TEXT,                     -- +E.164 for people when known
  person_key TEXT,                -- merges a person's @lid and phone chats
  source TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS contacts (
  jid TEXT PRIMARY KEY,
  phone TEXT,
  name TEXT,                      -- best known name (address book > profile > push name)
  name_rank INTEGER DEFAULT 0,
  source TEXT
);
CREATE TABLE IF NOT EXISTS messages (
  uid TEXT PRIMARY KEY,           -- id:<WhatsApp message id> (same on phone, Mac and web) or x:<hash> for exports
  chat_jid TEXT NOT NULL,
  stanza_id TEXT,
  ts REAL,                        -- unix seconds
  sent_at TEXT,                   -- local ISO-8601
  from_me INTEGER,
  sender_jid TEXT,
  sender_name TEXT,
  type TEXT,                      -- text photo video audio document sticker gif contact location link poll call system other
  text TEXT,
  media_id TEXT,
  starred INTEGER DEFAULT 0,
  source TEXT,                    -- mac:<host> | iphone:<udid> | web | export:<file>
  first_seen TEXT,
  last_seen TEXT
);
CREATE INDEX IF NOT EXISTS messages_chat_ts ON messages(chat_jid, ts);
CREATE INDEX IF NOT EXISTS messages_ts ON messages(ts);
CREATE TABLE IF NOT EXISTS media (
  id TEXT PRIMARY KEY,
  message_uid TEXT,
  kind TEXT,                      -- photos videos audio pdfs documents stickers other
  orig_name TEXT,
  size INTEGER,
  archive_path TEXT,              -- relative to the archive folder
  status TEXT,                    -- done | missing | skipped
  caption TEXT,
  lat REAL, lon REAL
);
CREATE INDEX IF NOT EXISTS media_msg ON media(message_uid);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, started TEXT, finished TEXT, host TEXT, source TEXT,
  new_messages INTEGER, total_messages INTEGER, ok INTEGER, note TEXT
);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
"""

FTS = """
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(text, sender_name, content='messages', content_rowid='rowid');
CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
  INSERT INTO messages_fts(rowid, text, sender_name) VALUES (new.rowid, new.text, new.sender_name); END;
CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
  INSERT INTO messages_fts(messages_fts, rowid, text, sender_name) VALUES ('delete', old.rowid, old.text, old.sender_name); END;
CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE OF text, sender_name ON messages BEGIN
  INSERT INTO messages_fts(messages_fts, rowid, text, sender_name) VALUES ('delete', old.rowid, old.text, old.sender_name);
  INSERT INTO messages_fts(rowid, text, sender_name) VALUES (new.rowid, new.text, new.sender_name); END;
"""

VIEW = """
DROP VIEW IF EXISTS timeline;
CREATE VIEW timeline AS
SELECT m.rowid AS id, m.uid, m.sent_at, m.ts, c.name AS conversation, c.kind AS chat_kind, c.jid AS chat_jid,
       CASE WHEN m.from_me THEN 'Me' ELSE m.sender_name END AS sender_name, m.from_me, m.type, m.text,
       md.archive_path AS media_path, m.source
FROM messages m JOIN chats c ON c.jid = m.chat_jid LEFT JOIN media md ON md.id = m.media_id
WHERE m.type != 'system';
"""


def open_master(path=MASTER):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    try:
        con.executescript(FTS)
    except sqlite3.OperationalError as e:  # very old sqlite without fts5
        log("full-text search unavailable: %s" % e)
    con.executescript(VIEW)
    return con


# ─────────────────────────────── helpers ───────────────────────────────

def norm_phone(p):
    if not p:
        return None
    d = re.sub(r"[^\d]", "", str(p))
    return ("+" + d) if len(d) >= 7 else None


def jid_kind(jid):
    if not jid:
        return "other"
    if jid.endswith("@g.us"):
        return "group"
    if jid.endswith("@broadcast"):
        return "status" if jid.startswith("status") else "broadcast"
    if jid.endswith("@s.whatsapp.net") or jid.endswith("@lid") or jid.endswith("@c.us"):
        return "person"
    if jid.startswith("export:"):
        return "person"
    if jid.endswith("@newsletter"):
        return "channel"
    return "other"


def jid_phone(jid):
    if jid and (jid.endswith("@s.whatsapp.net") or jid.endswith("@c.us")):
        return norm_phone(jid.split("@")[0].split(":")[0])
    return None


def safe_name(s, maxlen=80):
    s = re.sub(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]", "", s or "")
    s = s.replace("\u2011", "-").replace("\u00a0", " ")
    s = re.sub(r"[\x00-\x1f/\\:*?\"<>|]+", " ", s).strip().strip(".")
    s = re.sub(r"\s+", " ", s)
    return (s[:maxlen].strip() or "Unknown")


def slug(s, maxlen=24):
    s = re.sub(r"[^A-Za-z0-9]+", "-", s or "").strip("-")
    return (s[:maxlen] or "chat").lower()


def decode_push(v):
    """ZWAMESSAGE.ZPUSHNAME is base64 protobuf on recent WhatsApp builds (field 1 = display name);
    older builds store plain text. Returns the name or None."""
    if not v or not isinstance(v, str):
        return None
    import base64
    try:
        b = base64.b64decode(v, validate=True)
    except Exception:
        return v.strip() or None
    if len(b) >= 2 and b[0] == 0x0A and b[1] + 2 <= len(b):
        try:
            return b[2:2 + b[1]].decode("utf-8").strip() or None
        except UnicodeDecodeError:
            return None
    return None


def junk_name(n):
    """WhatsApp stores some names as base64 protobuf or masked numbers (+1∙∙∙∙40): never show those."""
    n = n.lstrip("~").strip()
    if not n or "\u2219" in n or "\u2022" in n or re.match(r"^\+[A-Za-z/+]", n):
        return True
    if re.match(r"^\+?[A-Za-z0-9+/]{3,}={0,2}$", n) and (n.endswith("=") or re.search(r"[A-Z].*[a-z].*\d|\d.*[A-Z]", n)) \
            and " " not in n and not re.match(r"^\+?\d+$", n):
        return True
    return False


def iso_local(ts):
    return dt.datetime.fromtimestamp(ts).replace(microsecond=0).isoformat()


EXT_KIND = {
    "jpg": "photos", "jpeg": "photos", "png": "photos", "heic": "photos", "heif": "photos", "gif": "photos",
    "mp4": "videos", "mov": "videos", "3gp": "videos", "m4v": "videos", "webm": "videos",
    "opus": "audio", "ogg": "audio", "m4a": "audio", "mp3": "audio", "aac": "audio", "wav": "audio", "amr": "audio",
    "pdf": "pdfs",
    "doc": "documents", "docx": "documents", "xls": "documents", "xlsx": "documents", "ppt": "documents",
    "pptx": "documents", "txt": "documents", "csv": "documents", "rtf": "documents", "pages": "documents",
    "numbers": "documents", "key": "documents", "zip": "documents", "vcf": "documents",
}


def media_kind(path, msg_type=None):
    ext = os.path.splitext(path or "")[1].lower().lstrip(".")
    if msg_type == "sticker" or ext == "webp":
        return "stickers"
    return EXT_KIND.get(ext, "other")


def copy_media(src, ts, chat_label, archive, orig_name=None, msg_type=None):
    """Copy one attachment into archive/media/<kind>/<YYYY>/<YYYY-MM>/ under a stable name.
    Returns (relative path, size, kind) or None. Never overwrites, so it is safe from two Macs."""
    if not src or not os.path.isfile(src):
        return None
    size = os.path.getsize(src)
    if size == 0:
        return None
    h = hashlib.sha1()
    with open(src, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    digest = h.hexdigest()[:10]
    name = orig_name or os.path.basename(src)
    ext = os.path.splitext(name)[1].lower() or os.path.splitext(src)[1].lower()
    kind = media_kind(name, msg_type)
    when = dt.datetime.fromtimestamp(ts or os.path.getmtime(src))
    rel_dir = os.path.join("media", kind, when.strftime("%Y"), when.strftime("%Y-%m"))
    base = "%s_%s_%s%s" % (when.strftime("%Y-%m-%d_%H%M%S"), slug(chat_label), digest, ext)
    rel = os.path.join(rel_dir, base)
    dst = os.path.join(archive, rel)
    if not os.path.exists(dst):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        tmp = dst + ".part"
        shutil.copyfile(src, tmp)
        os.replace(tmp, dst)
        try:
            os.utime(dst, (when.timestamp(), when.timestamp()))
        except OSError:
            pass
    return rel, size, kind


def sqlite_snapshot(src, dst):
    """Consistent read-only copy of a live SQLite db (WAL included), without touching the source."""
    if os.path.exists(dst):
        os.remove(dst)
    s = sqlite3.connect("file:%s?mode=ro" % src.replace("?", "%3f").replace("#", "%23"), uri=True)
    d = sqlite3.connect(dst)
    with d:
        s.backup(d)
    s.close()
    d.close()


# ─────────────────────────────── contacts ───────────────────────────────

class Names:
    """Resolves WhatsApp ids to names/phones from whatever side databases are available."""

    def __init__(self):
        self.by_jid = {}   # jid -> (rank, name)
        self.phone = {}    # jid (lid or pn) -> +phone

    def add(self, jid, name=None, rank=0, phone=None):
        if not jid:
            return
        if phone:
            p = norm_phone(phone)
            if p:
                self.phone[jid] = p
        if name:
            name = re.sub(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]", "", name).replace("\u2011", "-")
        if name and name.strip() and not junk_name(name):
            cur = self.by_jid.get(jid)
            if cur is None or rank > cur[0]:
                self.by_jid[jid] = (rank, name.strip())

    def phone_of(self, jid):
        return self.phone.get(jid) or jid_phone(jid)

    def name_of(self, jid):
        hit = self.by_jid.get(jid)
        if hit:
            return hit[1]
        p = self.phone_of(jid)
        if p:
            pn = p.lstrip("+") + "@s.whatsapp.net"
            hit = self.by_jid.get(pn)
            if hit:
                return hit[1]
        return None

    def rank_of(self, jid):
        hit = self.by_jid.get(jid)
        return hit[0] if hit else 0

    def load_contacts_v2(self, path):
        if not path or not os.path.isfile(path):
            return
        try:
            c = sqlite3.connect(path)
            for lid, waid, full, given, biz, phone in c.execute(
                    "SELECT ZLID, ZWHATSAPPID, ZFULLNAME, ZGIVENNAME, ZBUSINESSNAME, ZPHONENUMBER FROM ZWAADDRESSBOOKCONTACT"):
                name = full or given or biz
                ph = norm_phone(phone) or jid_phone(waid)
                for j in (lid, waid):
                    self.add(j, name, 50, ph)
            c.close()
        except sqlite3.Error as e:
            log("ContactsV2 unreadable: %s" % e)

    def load_lid(self, path):
        if not path or not os.path.isfile(path):
            return
        try:
            c = sqlite3.connect(path)
            for ident, phone, disp in c.execute("SELECT ZIDENTIFIER, ZPHONENUMBER, ZDISPLAYNAME FROM ZWAZACCOUNT"):
                self.add(ident, disp, 20, phone)
            try:
                for lid, phone in c.execute("SELECT ZLID, ZPHONENUMBER FROM ZWAPHONENUMBERLIDPAIR"):
                    self.add(lid, None, 0, phone)
            except sqlite3.Error:
                pass
            c.close()
        except sqlite3.Error as e:
            log("LID db unreadable: %s" % e)


# ─────────────────────────────── source A/B: ChatStorage.sqlite ───────────────────────────────

TYPE_MAP = {0: "text", 1: "photo", 2: "video", 3: "audio", 4: "contact", 5: "location", 6: "system",
            7: "link", 8: "document", 10: "system", 11: "gif", 12: "system", 15: "sticker", 46: "poll"}


def ingest_chatstorage(con, cs_path, names, source, archive, media_resolver, copy_files=True):
    """Upsert every message of a WhatsApp ChatStorage.sqlite (Mac app or iPhone) into the master."""
    cs = sqlite3.connect(cs_path)
    cs.row_factory = sqlite3.Row
    tables = {r[0] for r in cs.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "ZWAMESSAGE" not in tables:
        raise RuntimeError("%s is not a WhatsApp ChatStorage database" % cs_path)

    # names that live inside ChatStorage itself
    if "ZWAPROFILEPUSHNAME" in tables:
        for r in cs.execute("SELECT ZJID, ZPUSHNAME FROM ZWAPROFILEPUSHNAME"):
            if r["ZPUSHNAME"]:
                names.add(r["ZJID"], "~" + r["ZPUSHNAME"], 5)
    members = {}
    if "ZWAGROUPMEMBER" in tables:
        for r in cs.execute("SELECT Z_PK, ZMEMBERJID, ZCONTACTNAME, ZFIRSTNAME FROM ZWAGROUPMEMBER"):
            members[r["Z_PK"]] = r["ZMEMBERJID"]
            names.add(r["ZMEMBERJID"], r["ZCONTACTNAME"] or r["ZFIRSTNAME"], 30)
    sessions = {}
    for r in cs.execute("SELECT Z_PK, ZCONTACTJID, ZPARTNERNAME, ZSESSIONTYPE FROM ZWACHATSESSION"):
        jid = r["ZCONTACTJID"]
        if not jid:
            continue
        sessions[r["Z_PK"]] = jid
        kind = jid_kind(jid)
        if kind == "person":
            names.add(jid, r["ZPARTNERNAME"], 40)
        upsert_chat(con, jid, kind, r["ZPARTNERNAME"] if kind != "person" else None, names, source)

    media_rows = {}
    if "ZWAMEDIAITEM" in tables:
        for r in cs.execute("SELECT Z_PK, ZMEDIALOCALPATH, ZTITLE, ZFILESIZE, ZLATITUDE, ZLONGITUDE, ZVCARDNAME, "
                            "ZMEDIAURL FROM ZWAMEDIAITEM"):
            media_rows[r["Z_PK"]] = r

    now = now_iso()
    new = 0
    seen = 0
    copied = 0
    rows = cs.execute("SELECT Z_PK, ZCHATSESSION, ZGROUPMEMBER, ZMEDIAITEM, ZMESSAGEDATE, ZISFROMME, ZFROMJID, "
                      "ZTOJID, ZMESSAGETYPE, ZTEXT, ZSTANZAID, ZPUSHNAME, ZSTARRED, ZGROUPEVENTTYPE FROM ZWAMESSAGE "
                      "ORDER BY ZMESSAGEDATE")
    for r in rows:
        chat = sessions.get(r["ZCHATSESSION"])
        if not chat or r["ZMESSAGEDATE"] is None:
            continue
        seen += 1
        ts = float(r["ZMESSAGEDATE"]) + APPLE_EPOCH
        mtype = TYPE_MAP.get(r["ZMESSAGETYPE"], "type-%s" % r["ZMESSAGETYPE"])
        from_me = 1 if r["ZISFROMME"] else 0
        if from_me:
            sender = None
        elif jid_kind(chat) == "group":
            sender = members.get(r["ZGROUPMEMBER"]) or None
        else:
            sender = r["ZFROMJID"] or chat
        push = decode_push(r["ZPUSHNAME"])
        if sender and push:
            names.add(sender, "~" + push, 5)
        text = r["ZTEXT"]
        m = media_rows.get(r["ZMEDIAITEM"]) if r["ZMEDIAITEM"] else None
        if m is not None:
            if mtype == "location" and m["ZLATITUDE"] is not None:
                text = text or ("%.5f,%.5f" % (m["ZLATITUDE"], m["ZLONGITUDE"]))
            if mtype == "contact" and m["ZVCARDNAME"]:
                text = text or m["ZVCARDNAME"]
            if m["ZTITLE"] and mtype in ("photo", "video", "document", "gif", "link") and not text:
                text = m["ZTITLE"]
        sid = r["ZSTANZAID"]
        uid = ("id:" + sid) if sid else ("x:" + hashlib.sha1(("%s|%s|%s" % (chat, ts, text)).encode()).hexdigest())
        exists = con.execute("SELECT media_id FROM messages WHERE uid=?", (uid,)).fetchone()
        media_id = exists["media_id"] if exists else None

        # attachments: copy once (also retries ones that were missing last time)
        if m is not None and copy_files and m["ZMEDIALOCALPATH"]:
            mid = "wa:" + (sid or uid)
            st = con.execute("SELECT status FROM media WHERE id=?", (mid,)).fetchone()
            if st is None or st["status"] != "done":
                src = media_resolver(m["ZMEDIALOCALPATH"])
                label = names.name_of(chat) or chat.split("@")[0]
                res = copy_media(src, ts, label, archive, None, mtype) if src else None
                if res:
                    rel, size, kind = res
                    con.execute("INSERT OR REPLACE INTO media(id, message_uid, kind, orig_name, size, archive_path, status, "
                                "caption, lat, lon) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                (mid, uid, kind, os.path.basename(m["ZMEDIALOCALPATH"]), size, rel, "done",
                                 m["ZTITLE"], m["ZLATITUDE"], m["ZLONGITUDE"]))
                    copied += 1
                elif st is None:
                    con.execute("INSERT OR IGNORE INTO media(id, message_uid, kind, orig_name, size, archive_path, status, "
                                "caption, lat, lon) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                (mid, uid, media_kind(m["ZMEDIALOCALPATH"], mtype),
                                 os.path.basename(m["ZMEDIALOCALPATH"]), m["ZFILESIZE"], None, "missing",
                                 m["ZTITLE"], m["ZLATITUDE"], m["ZLONGITUDE"]))
            media_id = mid
        if exists:
            con.execute("UPDATE messages SET last_seen=?, media_id=COALESCE(media_id, ?), "
                        "text=COALESCE(?, text), starred=MAX(starred, ?) WHERE uid=?",
                        (now, media_id, text, 1 if r["ZSTARRED"] else 0, uid))
        else:
            con.execute("INSERT INTO messages(uid, chat_jid, stanza_id, ts, sent_at, from_me, sender_jid, sender_name, "
                        "type, text, media_id, starred, source, first_seen, last_seen) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (uid, chat, sid, ts, iso_local(ts), from_me, sender, None, mtype, text, media_id,
                         1 if r["ZSTARRED"] else 0, source, now, now))
            new += 1
    cs.close()
    save_names(con, names, source)
    con.commit()
    return {"seen": seen, "new": new, "media_copied": copied}


def upsert_chat(con, jid, kind, name, names, source):
    phone = names.phone_of(jid) if kind == "person" else None
    row = con.execute("SELECT name FROM chats WHERE jid=?", (jid,)).fetchone()
    if row is None:
        con.execute("INSERT INTO chats(jid, kind, name, phone, source, updated_at) VALUES (?,?,?,?,?,?)",
                    (jid, kind, name, phone, source, now_iso()))
    else:
        con.execute("UPDATE chats SET name=COALESCE(?, name), phone=COALESCE(?, phone), updated_at=? WHERE jid=?",
                    (name, phone, now_iso(), jid))


def save_names(con, names, source):
    for jid, (rank, name) in names.by_jid.items():
        phone = names.phone_of(jid)
        row = con.execute("SELECT name_rank FROM contacts WHERE jid=?", (jid,)).fetchone()
        if row is None:
            con.execute("INSERT INTO contacts(jid, phone, name, name_rank, source) VALUES (?,?,?,?,?)",
                        (jid, phone, name, rank, source))
        elif rank >= (row["name_rank"] or 0):
            con.execute("UPDATE contacts SET name=?, name_rank=?, phone=COALESCE(?, phone) WHERE jid=?",
                        (name, rank, phone, jid))
    for jid, phone in names.phone.items():
        con.execute("INSERT OR IGNORE INTO contacts(jid, phone, name, name_rank, source) VALUES (?,?,?,?,?)",
                    (jid, phone, None, 0, source))
        con.execute("UPDATE contacts SET phone=COALESCE(phone, ?) WHERE jid=?", (phone, jid))


def wake_whatsapp(archive, longest=240, quiet=30, shortest=45):
    """WhatsApp for Mac only downloads messages while it is open. If it's closed, its database stands still and
    every sync "succeeds" with nothing new. So open it hidden, in the background, and wait until it stops writing.
    It stays open afterwards. Turn off with "open_whatsapp": false in archive/_sync/config.json."""
    if sys.platform != "darwin" or not load_config(archive).get("open_whatsapp", True):
        return False
    if subprocess.run(["pgrep", "-x", "WhatsApp"], capture_output=True).returncode == 0:
        return False
    if subprocess.run(["open", "-gj", "-b", "net.whatsapp.WhatsApp"], capture_output=True).returncode != 0:
        log("WhatsApp is closed and could not be opened; reading what it saved last time")
        return False
    log("WhatsApp was closed: opened it in the background to fetch new messages")
    files = [os.path.join(WA_GROUP, "ChatStorage.sqlite" + x) for x in ("", "-wal")]
    stamp = lambda: [(os.stat(p).st_mtime, os.stat(p).st_size) if os.path.exists(p) else None for p in files]
    start = changed = time.monotonic()
    last = stamp()
    while time.monotonic() - start < longest:
        time.sleep(3)
        now = stamp()
        if now != last:
            last, changed = now, time.monotonic()
        elif time.monotonic() - changed >= quiet and time.monotonic() - start >= shortest:
            break
    return True


def extract_mac(con, archive):
    """Plan A: the WhatsApp app on this Mac."""
    cs = os.path.join(WA_GROUP, "ChatStorage.sqlite")
    if not os.path.isfile(cs):
        raise RuntimeError("WhatsApp for Mac isn't set up on this Mac (no %s). Install it from the App Store "
                           "or whatsapp.com/download, link it to your phone, let it sync, then retry." % cs)
    wake_whatsapp(archive)
    tmp = tempfile.mkdtemp(prefix="wa-mac-", dir=STATE)
    try:
        snaps = {}
        for f in ("ChatStorage.sqlite", "ContactsV2.sqlite", "LID.sqlite"):
            p = os.path.join(WA_GROUP, f)
            if os.path.isfile(p):
                snaps[f] = os.path.join(tmp, f)
                try:
                    sqlite_snapshot(p, snaps[f])
                except sqlite3.Error as e:
                    if f == "ChatStorage.sqlite":
                        raise RuntimeError("Can't read WhatsApp's database (%s). If macOS asked about "
                                           "\"access data from other apps\", allow it, or grant Full Disk Access "
                                           "to WhatsApp Sync.app (run.sh grant)." % e)
                    snaps.pop(f, None)
        names = Names()
        names.load_lid(snaps.get("LID.sqlite"))
        names.load_contacts_v2(snaps.get("ContactsV2.sqlite"))
        msg_root = os.path.join(WA_GROUP, "Message")

        def resolver(rel):
            p = os.path.join(msg_root, rel)
            return p if os.path.isfile(p) else None

        return ingest_chatstorage(con, snaps["ChatStorage.sqlite"], names, "mac:" + host_id(), archive, resolver)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ─────────────────────────────── source B: iPhone backup ───────────────────────────────

def list_backups(base=MOBILESYNC):
    out = []
    if not os.path.isdir(base):
        return out
    try:
        entries = os.listdir(base)
    except PermissionError:
        raise RuntimeError("macOS blocked reading %s. Grant Full Disk Access to the app you run this from "
                           "(Terminal, or WhatsApp Sync.app via run.sh grant)." % base)
    for d in entries:
        p = os.path.join(base, d)
        if not os.path.isfile(os.path.join(p, "Manifest.db")) and not os.path.isfile(os.path.join(p, "Manifest.plist")):
            continue
        info = {"dir": p, "udid": d, "name": "", "date": "", "encrypted": False}
        try:
            import plistlib
            with open(os.path.join(p, "Info.plist"), "rb") as f:
                pl = plistlib.load(f)
            info["name"] = pl.get("Device Name", "")
            info["date"] = str(pl.get("Last Backup Date", ""))
            info["product"] = pl.get("Product Type", "")
        except Exception:
            pass
        try:
            import plistlib
            with open(os.path.join(p, "Manifest.plist"), "rb") as f:
                info["encrypted"] = bool(plistlib.load(f).get("IsEncrypted"))
        except Exception:
            pass
        out.append(info)
    out.sort(key=lambda b: b.get("date", ""), reverse=True)
    return out


def extract_iphone(con, archive, backup_dir=None, password=None, copy_files=True):
    """Plan B: WhatsApp's full history from an iPhone backup (Finder/iTunes or idevicebackup2)."""
    if backup_dir and os.path.isfile(os.path.join(backup_dir, "Manifest.db")) is False and \
            os.path.isdir(backup_dir) and not os.path.isfile(os.path.join(backup_dir, "Manifest.plist")):
        # a folder of backups (e.g. an external drive): pick the newest inside it
        cands = list_backups(backup_dir)
        if not cands:
            raise RuntimeError("No iPhone backup found in %s" % backup_dir)
        backup_dir = cands[0]["dir"]
    if not backup_dir:
        cands = list_backups()
        if not cands:
            raise RuntimeError("No iPhone backup on this Mac. Make one: plug in the iPhone, then either "
                               "Finder ▸ iPhone ▸ Back up all data to this Mac ▸ Back Up Now, or "
                               "run.sh iphone-backup (uses idevicebackup2). Then rerun: run.sh iphone")
        backup_dir = cands[0]["dir"]
    import plistlib
    encrypted = False
    try:
        with open(os.path.join(backup_dir, "Manifest.plist"), "rb") as f:
            encrypted = bool(plistlib.load(f).get("IsEncrypted"))
    except Exception:
        pass
    udid = os.path.basename(backup_dir.rstrip("/"))
    log("iPhone backup: %s (%s)" % (backup_dir, "encrypted" if encrypted else "not encrypted"))
    work = tempfile.mkdtemp(prefix="wa-iphone-", dir=STATE)
    try:
        if encrypted:
            files = _decrypt_backup(backup_dir, password, work, copy_files)
        else:
            files = _plain_backup(backup_dir, work)
        if "ChatStorage.sqlite" not in files:
            raise RuntimeError("This backup has no WhatsApp data (is WhatsApp installed on that iPhone, and was "
                               "this a full backup?)")
        names = Names()
        names.load_lid(files.get("LID.sqlite"))
        names.load_contacts_v2(files.get("ContactsV2.sqlite"))
        resolver = files["_resolver"]
        return ingest_chatstorage(con, files["ChatStorage.sqlite"], names, "iphone:" + udid[:8], archive,
                                  resolver, copy_files)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _plain_backup(backup_dir, work):
    man = sqlite3.connect("file:%s?mode=ro" % os.path.join(backup_dir, "Manifest.db"), uri=True)
    rows = man.execute("SELECT fileID, relativePath FROM Files WHERE domain=? AND flags=1", (WA_DOMAIN,)).fetchall()
    man.close()
    index = {rel: fid for fid, rel in rows}
    out = {}
    for f in ("ChatStorage.sqlite", "ContactsV2.sqlite", "LID.sqlite"):
        fid = index.get(f)
        if fid:
            src = os.path.join(backup_dir, fid[:2], fid)
            if os.path.isfile(src):
                dst = os.path.join(work, f)
                shutil.copyfile(src, dst)
                for suffix in ("-wal", "-shm"):  # backups normally hold checkpointed dbs; copy if present
                    fid2 = index.get(f + suffix)
                    if fid2 and os.path.isfile(os.path.join(backup_dir, fid2[:2], fid2)):
                        shutil.copyfile(os.path.join(backup_dir, fid2[:2], fid2), dst + suffix)
                out[f] = dst

    def resolver(rel):
        fid = index.get("Message/" + rel) or index.get(rel)
        if not fid:
            return None
        p = os.path.join(backup_dir, fid[:2], fid)
        return p if os.path.isfile(p) else None

    out["_resolver"] = resolver
    log("backup index: %d WhatsApp files" % len(index))
    return out


def _decrypt_backup(backup_dir, password, work, copy_files):
    try:
        from iphone_backup_decrypt import EncryptedBackup  # optional: run.sh setup installs it
    except ImportError:
        raise RuntimeError("This backup is encrypted. Install the decrypter once with  run.sh setup  and rerun "
                           "run.sh iphone (it asks for the backup password).")
    if not password:
        password = os.environ.get("WHATSAPP_BACKUP_PASSWORD") or getpass.getpass("iPhone backup password: ")
    log("decrypting the backup keys (takes ~30 s)…")
    eb = EncryptedBackup(backup_directory=backup_dir, passphrase=password)
    out = {}
    for f in ("ChatStorage.sqlite", "ContactsV2.sqlite", "LID.sqlite"):
        dst = os.path.join(work, f)
        try:
            eb.extract_file(relative_path=f, domain_like=WA_DOMAIN, output_filename=dst)
            out[f] = dst
        except Exception as e:
            if f == "ChatStorage.sqlite":
                raise RuntimeError("Couldn't extract WhatsApp from the encrypted backup: %s" % e)
    media_dir = os.path.join(work, "media")
    if copy_files:
        log("decrypting WhatsApp media from the backup (can take a while)…")
        try:
            n = eb.extract_files(relative_paths_like="Message/Media/%", domain_like=WA_DOMAIN,
                                 output_folder=media_dir, preserve_folders=True)
            log("decrypted %s media files" % n)
        except TypeError:  # older package without preserve_folders
            eb.extract_files(relative_paths_like="Message/Media/%", domain_like=WA_DOMAIN, output_folder=media_dir)
        except Exception as e:
            log("media decryption failed (%s); continuing with text only" % e)

    def resolver(rel):
        for cand in (os.path.join(media_dir, "Message", rel), os.path.join(media_dir, rel),
                     os.path.join(media_dir, os.path.basename(rel))):
            if os.path.isfile(cand):
                return cand
        return None

    out["_resolver"] = resolver
    return out


# ─────────────────────────────── source C: web linked device (JSONL) ───────────────────────────────

WEB_TYPES = {"conversation": "text", "extendedTextMessage": "text", "imageMessage": "photo",
             "videoMessage": "video", "audioMessage": "audio", "documentMessage": "document",
             "documentWithCaptionMessage": "document", "stickerMessage": "sticker", "contactMessage": "contact",
             "contactsArrayMessage": "contact", "locationMessage": "location", "liveLocationMessage": "location",
             "pollCreationMessage": "poll", "pollCreationMessageV3": "poll", "protocolMessage": "system",
             "reactionMessage": "reaction", "call": "call"}


def import_web(con, archive, web_dir):
    files = sorted(f for f in os.listdir(web_dir) if f.endswith(".jsonl") or f.endswith(".jsonl.gz"))
    if not files:
        raise RuntimeError("No history files in %s yet. Run:  run.sh web  (scan the QR with your phone)" % web_dir)
    names = Names()
    now = now_iso()
    new = seen = copied = 0
    media_files = {}  # message id -> file (written by history.mjs --media, after the message line)
    for fn in files:
        opener = gzip.open if fn.endswith(".gz") else open
        with opener(os.path.join(web_dir, fn), "rt", encoding="utf-8") as f:
            for line in f:
                if '"media"' in line:
                    try:
                        o = json.loads(line)
                        if o.get("kind") == "media":
                            media_files[o["id"]] = o["file"]
                    except (ValueError, KeyError):
                        pass
    for fn in files:
        path = os.path.join(web_dir, fn)
        opener = gzip.open if fn.endswith(".gz") else open
        with opener(path, "rt", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                k = o.get("kind")
                if k == "contact":
                    names.add(o.get("id"), o.get("name"), 50, o.get("phone"))
                    if o.get("notify"):
                        names.add(o.get("id"), "~" + o["notify"], 5)
                    if o.get("lid") and o.get("phone"):
                        names.add(o["lid"], o.get("name"), 50, o["phone"])
                elif k == "lidmap":
                    names.add(o.get("lid"), None, 0, o.get("phone"))
                elif k == "chat":
                    jid = o.get("id")
                    if jid:
                        kind = jid_kind(jid)
                        if kind == "person":
                            names.add(jid, o.get("name"), 40)
                        upsert_chat(con, jid, kind, o.get("name") if kind != "person" else None, names, "web")
                elif k == "message":
                    chat = o.get("chat")
                    if not chat or not o.get("ts") or chat == "status@broadcast":
                        continue
                    mtype = WEB_TYPES.get(o.get("type"), o.get("type") or "other")
                    if mtype == "reaction":
                        continue
                    seen += 1
                    ts = float(o["ts"])
                    uid = "id:" + o["id"] if o.get("id") else "x:" + hashlib.sha1(line.encode()).hexdigest()
                    sender = None if o.get("fromMe") else (o.get("participant") or chat)
                    if sender and o.get("pushName"):
                        names.add(sender, "~" + o["pushName"], 5)
                    if con.execute("SELECT 1 FROM chats WHERE jid=?", (chat,)).fetchone() is None:
                        upsert_chat(con, chat, jid_kind(chat), None, names, "web")
                    media_id = None
                    mf = o.get("mediaFile") or media_files.get(o.get("id"))
                    if mf:
                        mp = mf if os.path.isabs(mf) else os.path.join(web_dir, mf)
                        res = copy_media(mp, ts, names.name_of(chat) or chat.split("@")[0], archive,
                                         o.get("fileName"), mtype)
                        if res:
                            media_id = "wa:" + (o.get("id") or uid)
                            con.execute("INSERT OR REPLACE INTO media(id, message_uid, kind, orig_name, size, archive_path, "
                                        "status, caption) VALUES (?,?,?,?,?,?,?,?)",
                                        (media_id, uid, res[2], o.get("fileName") or os.path.basename(mp), res[1],
                                         res[0], "done", o.get("caption")))
                            copied += 1
                    text = o.get("text") or o.get("caption")
                    if con.execute("SELECT 1 FROM messages WHERE uid=?", (uid,)).fetchone():
                        con.execute("UPDATE messages SET last_seen=?, text=COALESCE(text, ?), "
                                    "media_id=COALESCE(media_id, ?) WHERE uid=?", (now, text, media_id, uid))
                    else:
                        con.execute("INSERT INTO messages(uid, chat_jid, stanza_id, ts, sent_at, from_me, sender_jid, "
                                    "sender_name, type, text, media_id, source, first_seen, last_seen) "
                                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                    (uid, chat, o.get("id"), ts, iso_local(ts), 1 if o.get("fromMe") else 0, sender,
                                     None, mtype, text, media_id, "web", now, now))
                        new += 1
    save_names(con, names, "web")
    con.commit()
    return {"seen": seen, "new": new, "media_copied": copied, "files": len(files)}


# ─────────────────────────────── source D: "Export chat" files ───────────────────────────────

LRM = "‎‏‪‬ ﻿"
RX_IOS = re.compile(r"^\[(\d{1,4}[./-]\d{1,2}[./-]\d{1,4}),?\s+(\d{1,2}[:.]\d{2}(?:[:.]\d{2})?)\s*([AaPp]\.?\s?[Mm]\.?)?\]\s*(.*)$")
RX_ANDROID = re.compile(r"^(\d{1,4}[./-]\d{1,2}[./-]\d{1,4}),?\s+(\d{1,2}[:.]\d{2}(?:[:.]\d{2})?)\s*([AaPp]\.?\s?[Mm]\.?)?\s+[-–]\s+(.*)$")
RX_ATTACH = re.compile(r"<(?:attached|anexo|adjunto|Anhang|pièce jointe|allegato):\s*([^>]+)>", re.I)
RX_ATTACH_ANDROID = re.compile(r"^(\S+\.(?:jpg|jpeg|png|webp|mp4|opus|pdf|vcf|docx?|xlsx?|m4a|mov|gif))\s*\((?:file attached|archivo adjunto|arquivo anexado|Datei angehängt|fichier joint)\)", re.I)


def _date_order(samples):
    """Decide D/M vs M/D from all dates in the file."""
    first_big = second_big = False
    for a, b in samples:
        if a > 12:
            first_big = True
        if b > 12:
            second_big = True
    if second_big and not first_big:
        return "MD"
    return "DM"


def parse_export_text(text):
    lines = text.replace("\r\n", "\n").split("\n")
    raw = []
    for ln in lines:
        clean = ln.lstrip(LRM).replace(" ", " ")
        m = RX_IOS.match(clean) or RX_ANDROID.match(clean)
        if m:
            raw.append([m.group(1), m.group(2), m.group(3), m.group(4)])
        elif raw:
            raw[-1][3] += "\n" + ln.strip(LRM)
    samples = []
    for d, _, _, _ in raw:
        parts = re.split(r"[./-]", d)
        if len(parts) == 3 and len(parts[0]) <= 2:
            samples.append((int(parts[0]), int(parts[1])))
    order = _date_order(samples)
    out = []
    for d, t, ampm, rest in raw:
        parts = [int(x) for x in re.split(r"[./-]", d)]
        if len(str(re.split(r"[./-]", d)[0])) == 4:
            y, mo, da = parts
        elif order == "MD":
            mo, da, y = parts
        else:
            da, mo, y = parts
        if y < 100:
            y += 2000
        tparts = [int(x) for x in re.split(r"[:.]", t)]
        hh, mm = tparts[0], tparts[1]
        ss = tparts[2] if len(tparts) > 2 else 0
        if ampm:
            ap = ampm.lower().replace(".", "").replace(" ", "")
            if ap.startswith("p") and hh < 12:
                hh += 12
            if ap.startswith("a") and hh == 12:
                hh = 0
        try:
            when = dt.datetime(y, mo, da, hh, mm, ss)
        except ValueError:
            continue
        rest = rest.lstrip(LRM)
        if ": " in rest:
            sender, body = rest.split(": ", 1)
        else:
            sender, body = None, rest  # system line ("Messages are end-to-end encrypted…")
        out.append({"when": when, "sender": sender.strip(LRM).strip() if sender else None, "text": body.strip(LRM)})
    return out


def import_export(con, archive, path, me_names=None):
    """Import one exported chat (.zip, _chat.txt, or a folder holding one)."""
    me_names = {n.strip().lower() for n in (me_names or []) if n.strip()}
    tmp = None
    src_dir = None
    if os.path.isdir(path):
        src_dir = path
    elif zipfile.is_zipfile(path):
        tmp = tempfile.mkdtemp(prefix="wa-export-", dir=STATE)
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                target = os.path.normpath(os.path.join(tmp, info.filename))
                if not target.startswith(tmp + os.sep):
                    continue  # zip slip guard
                z.extract(info, tmp)
        src_dir = tmp
    try:
        if src_dir:
            txts = [os.path.join(dp, f) for dp, _, fs in os.walk(src_dir) for f in fs if f.endswith(".txt")]
            txts.sort(key=lambda p: (0 if os.path.basename(p).startswith("_chat") or "WhatsApp" in p else 1, p))
            if not txts:
                raise RuntimeError("No chat .txt inside %s" % path)
            txt = txts[0]
        else:
            txt, src_dir = path, os.path.dirname(path)
        with open(txt, "r", encoding="utf-8-sig", errors="replace") as f:
            msgs = parse_export_text(f.read())
        if not msgs:
            raise RuntimeError("Couldn't recognise any WhatsApp messages in %s" % txt)
        label = os.path.splitext(os.path.basename(path))[0]
        label = re.sub(r"^(WhatsApp Chat( with| -)?|Chat de WhatsApp con|WhatsApp-Chat mit)\s*", "", label, flags=re.I)
        label = label.strip(" -_") or "export"
        senders = {}
        for m in msgs:
            if m["sender"]:
                senders[m["sender"]] = senders.get(m["sender"], 0) + 1
        others = [s for s in senders if s.lower() not in me_names]
        kind = "group" if len(others) > 1 else "person"
        chat_jid = "export:" + label
        con.execute("INSERT OR IGNORE INTO chats(jid, kind, name, source, updated_at) VALUES (?,?,?,?,?)",
                    (chat_jid, kind, label, "export", now_iso()))
        con.execute("UPDATE chats SET name=COALESCE(name, ?) WHERE jid=?", (label, chat_jid))
        now = now_iso()
        new = copied = 0
        for m in msgs:
            ts = time.mktime(m["when"].timetuple())
            text = m["text"]
            att = RX_ATTACH.search(text) or RX_ATTACH_ANDROID.match(text)
            mtype = "text" if m["sender"] else "system"
            media_id = None
            uid = "x:" + hashlib.sha1(("%s|%s|%s|%s" % (label, ts, m["sender"], text)).encode()).hexdigest()
            if att:
                fname = att.group(1).strip()
                fpath = None
                for dp, _, fs in os.walk(src_dir):
                    if fname in fs:
                        fpath = os.path.join(dp, fname)
                        break
                ext = os.path.splitext(fname)[1].lower().lstrip(".")
                mtype = {"photos": "photo", "videos": "video", "audio": "audio", "stickers": "sticker"}.get(
                    media_kind(fname), "document")
                text = (RX_ATTACH.sub("", text) if RX_ATTACH.search(text) else "").strip() or None
                res = copy_media(fpath, ts, label, archive, fname, mtype) if fpath else None
                media_id = "ex:" + uid[2:]
                con.execute("INSERT OR IGNORE INTO media(id, message_uid, kind, orig_name, size, archive_path, status) "
                            "VALUES (?,?,?,?,?,?,?)",
                            (media_id, uid, res[2] if res else media_kind(fname), fname, res[1] if res else None,
                             res[0] if res else None, "done" if res else "missing"))
                if res:
                    copied += 1
                del ext
            is_me = bool(m["sender"]) and m["sender"].lower() in me_names
            if con.execute("SELECT 1 FROM messages WHERE uid=?", (uid,)).fetchone():
                con.execute("UPDATE messages SET last_seen=? WHERE uid=?", (now, uid))
                continue
            con.execute("INSERT INTO messages(uid, chat_jid, ts, sent_at, from_me, sender_jid, sender_name, type, text, "
                        "media_id, source, first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (uid, chat_jid, ts, iso_local(ts), 1 if is_me else 0, None,
                         None if is_me else m["sender"], mtype, text, media_id,
                         "export:" + os.path.basename(path), now, now))
            new += 1
        con.commit()
        return {"chat": label, "messages": len(msgs), "new": new, "media_copied": copied,
                "senders": sorted(senders, key=lambda s: -senders[s])[:6]}
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


# ─────────────────────────────── drops (two Macs) ───────────────────────────────

def publish_drop(con, archive):
    """Write this Mac's extraction to archive/_sync/drops/<host>.db (only this Mac writes it)."""
    con.commit()
    drops = os.path.join(archive, "_sync", "drops")
    os.makedirs(drops, exist_ok=True)
    local = os.path.join(STATE, "drop.db")
    if os.path.exists(local):
        os.remove(local)
    d = sqlite3.connect(local)
    with d:
        con.backup(d)
    d.close()
    dst = os.path.join(drops, host_id() + ".db")
    shutil.copyfile(local, dst + ".part")
    os.replace(dst + ".part", dst)
    os.remove(local)


def merge_drops(con, archive):
    drops = os.path.join(archive, "_sync", "drops")
    me = host_id() + ".db"
    merged = []
    if not os.path.isdir(drops):
        return merged
    for fn in sorted(os.listdir(drops)):
        if not fn.endswith(".db") or fn == me:
            continue
        src = os.path.join(drops, fn)
        local = os.path.join(STATE, "merge-" + fn)
        try:
            shutil.copyfile(src, local)
            con.execute("ATTACH DATABASE ? AS d", (local,))
            before = con.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            con.execute("INSERT OR IGNORE INTO chats SELECT * FROM d.chats")
            con.execute("UPDATE chats SET name = (SELECT dc.name FROM d.chats dc WHERE dc.jid = chats.jid) "
                        "WHERE name IS NULL AND jid IN (SELECT jid FROM d.chats WHERE name IS NOT NULL)")
            con.execute("INSERT OR IGNORE INTO contacts SELECT * FROM d.contacts")
            con.execute("""UPDATE contacts SET name = (SELECT dc.name FROM d.contacts dc WHERE dc.jid = contacts.jid),
                           name_rank = (SELECT dc.name_rank FROM d.contacts dc WHERE dc.jid = contacts.jid)
                           WHERE jid IN (SELECT dc.jid FROM d.contacts dc WHERE dc.name_rank > contacts.name_rank)""")
            con.execute("INSERT OR IGNORE INTO media SELECT * FROM d.media")
            con.execute("UPDATE media SET archive_path=(SELECT dm.archive_path FROM d.media dm WHERE dm.id=media.id), "
                        "status='done' WHERE status!='done' AND id IN (SELECT id FROM d.media WHERE status='done')")
            cols = "uid, chat_jid, stanza_id, ts, sent_at, from_me, sender_jid, sender_name, type, text, media_id, " \
                   "starred, source, first_seen, last_seen"
            con.execute("INSERT OR IGNORE INTO messages(%s) SELECT %s FROM d.messages" % (cols, cols))
            con.commit()
            con.execute("DETACH DATABASE d")
            after = con.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            merged.append((fn[:-3], after - before))
        except sqlite3.Error as e:
            log("couldn't merge drop %s: %s" % (fn, e))
            try:
                con.execute("DETACH DATABASE d")
            except sqlite3.Error:
                pass
        finally:
            if os.path.exists(local):
                os.remove(local)
    return merged


# ─────────────────────────────── config / primary Mac ───────────────────────────────

def config_path(archive):
    return os.path.join(archive, "_sync", "config.json")


def load_config(archive):
    try:
        with open(config_path(archive)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_config(archive, cfg):
    os.makedirs(os.path.join(archive, "_sync"), exist_ok=True)
    tmp = config_path(archive) + ".part"
    with open(tmp, "w") as f:
        json.dump(cfg, f, indent=2, sort_keys=True)
    os.replace(tmp, config_path(archive))


def is_primary(archive):
    cfg = load_config(archive)
    p = cfg.get("primary")
    if not p:
        cfg["primary"] = host_id()
        save_config(archive, cfg)
        return True
    return p == host_id()


# ─────────────────────────────── rendering ───────────────────────────────

def resolve_names(con):
    """Fill chats.name/person_key and messages.sender_name from contacts."""
    contacts = {r["jid"]: (r["name"], r["phone"]) for r in con.execute("SELECT jid, name, phone FROM contacts")}

    def best(jid):
        n, p = contacts.get(jid, (None, None))
        p = p or jid_phone(jid)
        if (not n or n.startswith("~")) and p:
            n2, _ = contacts.get(p.lstrip("+") + "@s.whatsapp.net", (None, None))
            if n2 and not n2.startswith("~"):
                n = n2
        return n, p

    for r in con.execute("SELECT jid, kind, name, phone FROM chats").fetchall():
        if r["kind"] == "person" and not r["jid"].startswith("export:"):
            n, p = best(r["jid"])
            name = n or r["name"] or (p or r["jid"].split("@")[0])
            if name.startswith("~"):
                name = name[1:] + ((" " + p) if p else "")
            key = p or r["jid"]
            con.execute("UPDATE chats SET name=?, phone=COALESCE(?, phone), person_key=? WHERE jid=?",
                        (name, p, key, r["jid"]))
        else:
            con.execute("UPDATE chats SET person_key=jid, name=COALESCE(name, ?) WHERE jid=?",
                        (r["jid"].split("@")[0], r["jid"]))
    for r in con.execute("SELECT DISTINCT sender_jid FROM messages WHERE sender_jid IS NOT NULL").fetchall():
        n, p = best(r["sender_jid"])
        label = n or p or r["sender_jid"].split("@")[0]
        if label.startswith("~") and p:
            label = "%s (%s)" % (label, p)
        con.execute("UPDATE messages SET sender_name=? WHERE sender_jid=? AND (sender_name IS NULL OR sender_name!=?)",
                    (label, r["sender_jid"], label))
    con.commit()


def folder_for(chat):
    if chat["kind"] == "group":
        return "groups/%s (%s)" % (safe_name(chat["name"] or "Group", 60), chat["jid"].split("@")[0][-6:])
    if chat["kind"] in ("broadcast", "status", "channel", "other"):
        return "other/%s" % safe_name(chat["name"] or chat["jid"], 60)
    return "people/%s" % safe_name(chat["name"] or chat["phone"] or chat["jid"], 60)


def write_if_changed(path, content):
    try:
        with open(path, "r", encoding="utf-8") as f:
            if f.read() == content:
                return False
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(content)
    os.replace(tmp, path)
    return True


def md_escape(s):
    return (s or "").replace("\r", "")


def render(con, archive):
    resolve_names(con)
    chats = {r["jid"]: r for r in con.execute("SELECT * FROM chats")}
    folders = {}
    for jid, c in chats.items():
        folders[jid] = folder_for(c)
    # one folder per person: all chats sharing a person_key use the folder of the best-named one
    by_key = {}
    for jid, c in chats.items():
        if c["kind"] == "person" and c["person_key"]:
            by_key.setdefault(c["person_key"], []).append(jid)
    for key, jids in by_key.items():
        jids.sort(key=lambda j: (0 if chats[j]["name"] and not re.match(r"^[+\d ]+$", chats[j]["name"]) else 1, j))
        for j in jids:
            folders[j] = folders[jids[0]]

    rows = con.execute("""SELECT m.*, md.archive_path, md.kind AS media_kind, md.status AS media_status, md.orig_name
                          FROM messages m LEFT JOIN media md ON md.id = m.media_id
                          WHERE m.type NOT IN ('system') ORDER BY m.ts""").fetchall()
    by_month = {}
    by_day = {}
    stats = {}
    dedupe = set()
    for r in rows:
        folder = folders.get(r["chat_jid"], "other/unknown")
        when = dt.datetime.fromtimestamp(r["ts"])
        sender = "Me" if r["from_me"] else (r["sender_name"] or (chats.get(r["chat_jid"]) or {"name": "?"})["name"] or "?")
        text = md_escape(r["text"])
        key = (folder, when.strftime("%Y-%m-%d %H:%M"), (text or "")[:60], sender)
        if key in dedupe:
            continue  # same message seen from an export and a database
        dedupe.add(key)
        body = text.replace("\n", "\n  ") if text else ""
        extras = []
        if r["media_id"]:
            label = {"photo": "photo", "video": "video", "audio": "voice note", "sticker": "sticker",
                     "gif": "gif", "document": "file"}.get(r["type"], "attachment")
            if r["archive_path"]:
                extras.append("[%s](%s)" % (label if r["type"] != "document" else (r["orig_name"] or "file"),
                                            "{ROOT}" + r["archive_path"].replace(" ", "%20")))
            else:
                extras.append("(%s not archived)" % label)
        if r["type"] == "location" and text and re.match(r"^-?\d+\.\d+,-?\d+\.\d+$", text):
            body = "📍 [%s](https://maps.apple.com/?ll=%s)" % (text, text)
        elif r["type"] == "contact":
            body = "📇 " + body
        elif r["type"] == "poll":
            body = "📊 " + (body or "poll")
        elif r["type"] == "call":
            body = "📞 call"
        elif r["type"].startswith("type-") and not body and not extras:
            continue  # unknown event with nothing to show
        star = " ⭐" if r["starred"] else ""
        line = "- **%s %s:** %s%s%s" % (when.strftime("%H:%M"), sender, body,
                                       (" " + " ".join(extras)) if extras else "", star)
        by_month.setdefault((folder, when.strftime("%Y-%m")), []).append((when, line))
        by_day.setdefault(when.strftime("%Y-%m-%d"), []).append((when, folder, line))
        s = stats.setdefault(folder, {"count": 0, "first": when, "last": when, "chat": chats.get(r["chat_jid"])})
        s["count"] += 1
        s["last"] = when

    written = 0
    conv_root = os.path.join(archive, "conversations")
    for (folder, month), items in by_month.items():
        title = folder.split("/", 1)[1]
        out = ["# %s — %s" % (title, month), ""]
        day = None
        for when, line in items:
            d = when.strftime("%Y-%m-%d (%a)")
            if d != day:
                out += ["", "## " + d, ""]
                day = d
            out.append(line.replace("{ROOT}", "../../../"))
        if write_if_changed(os.path.join(conv_root, folder, month + ".md"), "\n".join(out) + "\n"):
            written += 1
    for day, items in by_day.items():
        out = ["# %s" % dt.datetime.strptime(day, "%Y-%m-%d").strftime("%Y-%m-%d (%A)"), ""]
        cur = None
        for when, folder, line in sorted(items, key=lambda x: (x[1], x[0])):
            if folder != cur:
                out += ["", "## %s" % folder.split("/", 1)[1], "",
                        "[conversation](../../conversations/%s/%s.md)" % (folder.replace(" ", "%20"), day[:7]), ""]
                cur = folder
            out.append(line.replace("{ROOT}", "../../"))
        if write_if_changed(os.path.join(archive, "days", day[:4], day + ".md"), "\n".join(out) + "\n"):
            written += 1

    total = con.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    srcs = con.execute("SELECT CASE WHEN instr(source, ':')>0 THEN substr(source,1,instr(source,':')-1) ELSE source END s, "
                       "COUNT(*) n, MIN(sent_at) a, MAX(sent_at) b FROM messages GROUP BY s").fetchall()
    idx = ["# WhatsApp archive — index", "",
           "Generated %s by whatsapp-sync. %d messages in %d conversations. Read `README.md` for the layout." %
           (now_iso(), total, len(stats)), "",
           "Sources: " + ", ".join("%s %d (%s → %s)" % (r["s"], r["n"], (r["a"] or "")[:10], (r["b"] or "")[:10])
                                   for r in srcs), "",
           "| Conversation | Type | Messages | First | Last |", "|---|---|---:|---|---|"]
    for folder, s in sorted(stats.items(), key=lambda kv: kv[1]["last"], reverse=True):
        kind, name = folder.split("/", 1)
        link = "conversations/%s/%s.md" % (folder.replace(" ", "%20").replace("(", "%28").replace(")", "%29"),
                                           s["last"].strftime("%Y-%m"))
        idx.append("| [%s](%s) | %s | %d | %s | %s |" % (name.replace("|", "/"), link, {"people": "person", "groups": "group"}.get(kind, kind),
                                                        s["count"], s["first"].strftime("%Y-%m-%d"),
                                                        s["last"].strftime("%Y-%m-%d")))
    write_if_changed(os.path.join(archive, "INDEX.md"), "\n".join(idx) + "\n")
    readme_src = os.path.join(HERE, "ARCHIVE_README.md")
    if os.path.isfile(readme_src):
        with open(readme_src, encoding="utf-8") as f:
            write_if_changed(os.path.join(archive, "README.md"), f.read())
    # published read-only copy of the database
    con.commit()
    tmp = os.path.join(STATE, "publish.db")
    if os.path.exists(tmp):
        os.remove(tmp)
    d = sqlite3.connect(tmp)
    with d:
        con.backup(d)
    d.execute("PRAGMA journal_mode=DELETE")   # a plain file: readers then leave no -wal/-shm behind in iCloud
    d.close()
    shutil.copyfile(tmp, os.path.join(archive, "messages.db.part"))
    os.replace(os.path.join(archive, "messages.db.part"), os.path.join(archive, "messages.db"))
    os.remove(tmp)
    for leftover in ("messages.db-wal", "messages.db-shm"):   # belonged to the file just replaced
        try:
            os.remove(os.path.join(archive, leftover))
        except OSError:
            pass
    return {"files_written": written, "conversations": len(stats), "messages": total}


def write_status(con, archive, extra=None):
    runs = [dict(r) for r in con.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 30")]
    st = {"generated": now_iso(), "host": host_id(), "primary": load_config(archive).get("primary"),
          "messages": con.execute("SELECT COUNT(*) FROM messages").fetchone()[0],
          "conversations": con.execute("SELECT COUNT(*) FROM chats").fetchone()[0],
          "media": {r["status"]: r["n"] for r in con.execute("SELECT status, COUNT(*) n FROM media GROUP BY status")},
          "by_source": {r["s"]: r["n"] for r in con.execute("SELECT source s, COUNT(*) n FROM messages GROUP BY source")},
          "runs": runs}
    if extra:
        st.update(extra)
    os.makedirs(os.path.join(archive, "_sync"), exist_ok=True)
    write_if_changed(os.path.join(archive, "_sync", "status.json"), json.dumps(st, indent=2, default=str))
    return st


# ─────────────────────────────── commands ───────────────────────────────

def record_run(con, source, started, before, ok, note):
    total = con.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    con.execute("INSERT INTO runs(started, finished, host, source, new_messages, total_messages, ok, note) "
                "VALUES (?,?,?,?,?,?,?,?)", (started, now_iso(), host_id(), source, total - before, total,
                                             1 if ok else 0, note))
    con.commit()
    return total - before


def finish(con, archive, render_too=True):
    publish_drop(con, archive)
    if not is_primary(archive):
        log("this Mac (%s) isn't the primary (%s): published its drop; the primary will render it. "
            "Use take-over to make this Mac the primary." % (host_id(), load_config(archive).get("primary")))
        write_status(con, archive)
        return
    merged = merge_drops(con, archive)
    for h, n in merged:
        log("merged drop from %s: %d new" % (h, n))
    if render_too:
        res = render(con, archive)
        log("rendered: %(messages)d messages, %(conversations)d conversations, %(files_written)d files changed" % res)
    write_status(con, archive)


def run_source(args, source, fn):
    os.makedirs(ARCHIVE, exist_ok=True)
    con = open_master()
    started = now_iso()
    before = con.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    try:
        res = fn(con)
        log("%s: %s" % (source, json.dumps(res, default=str)))
        record_run(con, source, started, before, True, json.dumps(res, default=str)[:500])
    except Exception as e:
        record_run(con, source, started, before, False, str(e)[:500])
        write_status(con, ARCHIVE, {"last_error": str(e)})
        log("✗ %s" % e)
        if os.environ.get("WHATSAPP_SYNC_DEBUG"):
            raise
        return 1
    finish(con, ARCHIVE, not getattr(args, "no_render", False))
    log("archive: %s" % ARCHIVE)
    return 0


# ─────────────────────────────── Google Drive copy ───────────────────────────────
#
# A compact copy of the archive for Google Drive (where AIs read it through the Drive connector):
# all text (Markdown + messages.db), photos shrunk, documents/PDFs/voice notes as-is, no videos or
# stickers. Built locally in STATE/drive/ (only changed files are redone), then copied (never deletes on
# Drive) into Google Drive for desktop's "My Drive" folder when that app is signed in, else with
# `rclone copy` to an rclone remote. Settings: archive/_sync/config.json "drive" (see DRIVE_DEFAULTS).

DRIVE_DEFAULTS = {
    "enabled": True,
    "folder": "ChatGPT resources/whatsapp-archive",          # path inside My Drive
    "remote": "gdrive:ChatGPT resources/whatsapp-archive",   # rclone remote:path, used only without Drive for desktop
    "photo_max_px": 1280,      # longest side; 0 = copy photos as they are
    "photo_quality": 60,       # JPEG quality for shrunk photos
    "photos": True, "videos": False, "audio": True, "pdfs": True, "documents": True,
    "stickers": False, "other": True,
}
DRIVE_DIR = os.path.join(STATE, "drive", "whatsapp-archive")


def drive_settings(archive):
    s = dict(DRIVE_DEFAULTS)
    s.update(load_config(archive).get("drive") or {})
    return s


def _newer(src, dst):
    try:
        return os.stat(src).st_mtime > os.stat(dst).st_mtime + 1
    except OSError:
        return True


def _shrink_photo(src, dst, max_px, quality):
    """JPEG/PNG/HEIC → JPEG-in-place-name, longest side max_px, with sips (macOS). Falls back to a copy."""
    ext = os.path.splitext(src)[1].lower()
    if max_px and ext in (".jpg", ".jpeg") and shutil.which("sips"):
        tmp = dst + ".part"
        r = subprocess.run(["sips", "-Z", str(max_px), "-s", "format", "jpeg", "-s", "formatOptions", str(quality),
                            src, "--out", tmp], capture_output=True)
        if r.returncode == 0 and os.path.isfile(tmp):
            if os.path.getsize(tmp) < os.path.getsize(src):
                os.replace(tmp, dst)
                return
            os.remove(tmp)
    shutil.copyfile(src, dst)


def build_drive_copy(archive, out=DRIVE_DIR):
    """Refresh the compact copy. Returns counts. Only new or changed files are processed."""
    s = drive_settings(archive)
    os.makedirs(out, exist_ok=True)
    stats = {"text": 0, "photos": 0, "media": 0, "skipped_kinds": [k for k in
             ("photos", "videos", "audio", "pdfs", "documents", "stickers", "other") if not s.get(k)]}
    keep = set()
    for root, dirs, files in os.walk(archive):
        rel_root = os.path.relpath(root, archive)
        parts = [] if rel_root == "." else rel_root.split(os.sep)
        if parts and parts[0] == "_sync":
            if len(parts) == 1:
                dirs[:] = []           # status.json only; drops stay local
            files = [f for f in files if f == "status.json"]
        for f in files:
            if f.startswith(".") or f.endswith((".part", "-wal", "-shm", "-journal")):
                continue
            src = os.path.join(root, f)
            rel = os.path.normpath(os.path.join(rel_root, f))
            if parts and parts[0] == "media":
                kind = parts[1] if len(parts) > 1 else "other"
                if not s.get(kind, True):
                    continue
            dst = os.path.join(out, rel)
            keep.add(rel)
            if not _newer(src, dst):
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if parts and parts[0] == "media" and parts[1:2] == ["photos"]:
                _shrink_photo(src, dst, int(s.get("photo_max_px") or 0), int(s.get("photo_quality") or 60))
                stats["photos"] += 1
            elif f == "messages.db":
                tmp = dst + ".part"
                shutil.copyfile(src, tmp)   # the published file is complete on disk (written whole, then renamed)
                c = sqlite3.connect(tmp)
                c.execute("PRAGMA journal_mode=DELETE")
                c.execute("VACUUM")
                c.close()
                os.replace(tmp, dst)
                stats["text"] += 1
            else:
                shutil.copyfile(src, dst)
                stats["media" if parts and parts[0] == "media" else "text"] += 1
    # drop local files that no longer belong (Drive itself is never pruned)
    for root, _, files in os.walk(out):
        for f in files:
            rel = os.path.relpath(os.path.join(root, f), out)
            if rel != "DRIVE_README.md" and rel not in keep:
                os.remove(os.path.join(root, f))
    left_out = ", ".join(stats["skipped_kinds"]) or "nothing"
    write_if_changed(os.path.join(out, "DRIVE_README.md"),
                     "# WhatsApp archive (compact Google Drive copy)\n\n"
                     "A slimmed copy of the WhatsApp archive kept on Amol's Macs (`root/whatsapp-backups/archive`), "
                     "refreshed by whatsapp-sync after each run. Start at `README.md`, then `INDEX.md`; SQL in "
                     "`messages.db` (full-text table `messages_fts`, view `timeline`).\n\n"
                     "Differences from the full archive: photos are shrunk to %spx; left out: %s "
                     "(their rows and file names are still in `messages.db` and the Markdown, so you can see they "
                     "existed). Files removed from the archive are not deleted here.\n"
                     % (s.get("photo_max_px") or "full ", left_out))
    size = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(out) for f in fs)
    stats["size_mb"] = round(size / 1e6, 1)
    return stats


def rclone_bin():
    return shutil.which("rclone") or next((p for p in ("/opt/homebrew/bin/rclone", "/usr/local/bin/rclone")
                                           if os.path.isfile(p)), None)


def drive_desktop_root():
    """'My Drive' of Google Drive for desktop, when it's signed in on this Mac (first account found)."""
    base = os.path.expanduser("~/Library/CloudStorage")
    try:
        accounts = sorted(d for d in os.listdir(base) if d.startswith("GoogleDrive-"))
    except OSError:
        return None
    for a in accounts:
        for name in ("My Drive", "Meine Ablage", "Mi unidad", "Mon Drive"):
            p = os.path.join(base, a, name)
            if os.path.isdir(p):
                return p
    return None


def drive_destination(archive):
    """('desktop', folder) when Google Drive for desktop is signed in, else ('rclone', remote:path)."""
    s = drive_settings(archive)
    root = drive_desktop_root()
    if root:
        return "desktop", os.path.join(root, s.get("folder") or DRIVE_DEFAULTS["folder"])
    return "rclone", s["remote"]


def upload_drive(archive, out=DRIVE_DIR):
    s = drive_settings(archive)
    kind, dest = drive_destination(archive)
    if kind == "desktop":   # Drive for desktop uploads it; copy only new/changed files, never delete
        sent = 0
        for root, _, files in os.walk(out):
            for f in files:
                if f.endswith(".part"):
                    continue
                src = os.path.join(root, f)
                dst = os.path.join(dest, os.path.relpath(src, out))
                if _newer(src, dst):
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(src, dst + ".part")
                    os.replace(dst + ".part", dst)
                    sent += 1
        return {"uploaded_files": sent, "remote": dest, "via": "Google Drive for desktop"}
    rc = rclone_bin()
    if not rc:
        raise RuntimeError("rclone isn't installed (run.sh drive-setup)")
    remote = s["remote"]
    name = remote.split(":", 1)[0] + ":"
    remotes = subprocess.run([rc, "listremotes"], capture_output=True, text=True).stdout.split()
    if name not in remotes:
        raise RuntimeError("rclone has no '%s' remote yet (run.sh drive-setup)" % name)
    r = subprocess.run([rc, "copy", out, remote, "--stats-one-line", "--stats", "0", "-v",
                        "--exclude", "*.part"], capture_output=True, text=True)
    if r.returncode != 0:
        err = (r.stderr.strip().splitlines() or ["?"])[-1]
        if "empty token" in err or "reconnect" in err or "invalid_grant" in err:
            err = "Google sign-in missing or expired: sign in to Google Drive for desktop (preferred) or run.sh drive-setup"
        raise RuntimeError("rclone copy failed: %s" % err)
    sent = len(re.findall(r": Copied \(", r.stderr))
    return {"uploaded_files": sent, "remote": remote}


def drive_step(archive, force=False):
    """Build + upload when there's something new. Never raises (a Drive hiccup mustn't fail the sync)."""
    s = drive_settings(archive)
    if not s.get("enabled") and not force:
        return None
    if not is_primary(archive):
        return None
    try:
        st = build_drive_copy(archive)
        changed = st["text"] + st["photos"] + st["media"]
        state = os.path.join(STATE, "drive", "last-upload")
        if changed or force or not os.path.exists(state):
            up = upload_drive(archive)
            st.update(up)
            with open(state, "w") as f:
                f.write(now_iso())
        log("drive: %s" % json.dumps(st))
        return st
    except Exception as e:
        log("drive: skipped (%s)" % e)
        return {"error": str(e)}


def cmd_drive(args):
    if args.build_only:
        log("drive copy: %s → %s" % (json.dumps(build_drive_copy(ARCHIVE)), DRIVE_DIR))
        return 0
    st = drive_step(ARCHIVE, force=True)
    return 1 if (st or {}).get("error") else 0


def cmd_run(args):
    if args.scheduled:
        cfg = load_config(ARCHIVE)
        con = open_master()
        last = con.execute("SELECT MAX(finished) FROM runs WHERE ok=1 AND source='mac'").fetchone()[0]
        hours = float(cfg.get("min_hours_between_runs", 3))
        if last and (dt.datetime.now() - dt.datetime.fromisoformat(last)).total_seconds() < hours * 3600:
            log("ran at %s; next run after %.0f h" % (last, hours))
            return 0
        if not os.path.isfile(os.path.join(WA_GROUP, "ChatStorage.sqlite")):
            log("WhatsApp for Mac not set up here; merging drops only")
            finish(con, ARCHIVE)
            return 0
    rc = run_source(args, "mac", lambda con: extract_mac(con, ARCHIVE))
    if rc == 0 and args.scheduled:
        drive_step(ARCHIVE)
    return rc


def cmd_iphone(args):
    if args.list:
        base = args.backup_dir or MOBILESYNC
        bs = list_backups(base)
        if not bs:
            print("No iPhone backups in %s" % base)
        for b in bs:
            print("%s  %-24s %s  %s" % (b["date"][:19], b.get("name", ""), "🔒" if b["encrypted"] else "  ", b["dir"]))
        return 0
    return run_source(args, "iphone", lambda con: extract_iphone(con, ARCHIVE, args.backup_dir, None,
                                                                 not args.no_media))


def cmd_web(args):
    d = args.dir or os.path.join(STATE, "web", "out")
    return run_source(args, "web", lambda con: import_web(con, ARCHIVE, d))


def cmd_import(args):
    me = (args.me or load_config(ARCHIVE).get("my_names") or [])
    if isinstance(me, str):
        me = [x for x in me.split(",")]

    def go(con):
        results = []
        for p in args.paths:
            p = os.path.expanduser(p)
            if os.path.isdir(p) and not any(f.endswith(".txt") for f in os.listdir(p)):
                for f in sorted(os.listdir(p)):
                    if f.lower().endswith(".zip"):
                        results.append(import_export(con, ARCHIVE, os.path.join(p, f), me))
            else:
                results.append(import_export(con, ARCHIVE, p, me))
        return results
    return run_source(args, "export", go)


def cmd_render(args):
    con = open_master()
    finish(con, ARCHIVE)
    return 0


def cmd_status(args):
    con = open_master()
    st = write_status(con, ARCHIVE)
    print("WhatsApp archive: %s" % ARCHIVE)
    print("this Mac: %s   primary Mac: %s" % (st["host"], st["primary"] or "not set"))
    print("messages: %d   conversations: %d   media: %s" % (st["messages"], st["conversations"], st["media"]))
    for s, n in sorted(st["by_source"].items()):
        print("  %-28s %d" % (s, n))
    span = con.execute("SELECT MIN(sent_at), MAX(sent_at) FROM messages").fetchone()
    print("history: %s → %s" % ((span[0] or "-")[:10], (span[1] or "-")[:10]))
    print("last runs:")
    for r in st["runs"][:8]:
        print("  %s %-7s %s +%s  %s" % (r["started"], r["source"], "✅" if r["ok"] else "❌", r["new_messages"],
                                        (r["note"] or "")[:90]))
    return 0


def cmd_doctor(args):
    ok = True

    def check(cond, good, bad):
        nonlocal ok
        print(("  ✅ " + good) if cond else ("  ❌ " + bad))
        if not cond:
            ok = False
        return cond

    print("WhatsApp Sync doctor (%s)" % host_id())
    print("Plan A · WhatsApp for Mac")
    cs = os.path.join(WA_GROUP, "ChatStorage.sqlite")
    if check(os.path.isfile(cs), "WhatsApp for Mac database found",
             "WhatsApp for Mac not set up (install it, link to your phone, wait for the sync)"):
        try:
            c = sqlite3.connect("file:%s?mode=ro" % cs, uri=True)
            n, a, b = c.execute("SELECT COUNT(*), MIN(ZMESSAGEDATE), MAX(ZMESSAGEDATE) FROM ZWAMESSAGE").fetchone()
            c.close()
            span = "%s → %s" % (iso_local(a + APPLE_EPOCH)[:10], iso_local(b + APPLE_EPOCH)[:10]) if a else "-"
            check(True, "readable: %d messages (%s)" % (n, span), "")
            if n < 20000:
                print("     ℹ️  A linked Mac only holds what the phone synced to it. For the full history use Plan B "
                      "(iPhone backup) or Plan C (web sync).")
        except sqlite3.Error as e:
            check(False, "", "can't read it: %s → allow \"access data from other apps\" or run.sh grant" % e)
    print("Plan B · iPhone backup")
    try:
        bs = list_backups()
        check(bool(bs), "%d backup(s); newest %s %s" % (len(bs), bs[0]["date"][:10], "(encrypted)" if bs[0]["encrypted"]
                                                       else "") if bs else "",
              "no iPhone backup in %s yet (Finder ▸ iPhone ▸ Back Up Now, or run.sh iphone-backup)" % MOBILESYNC)
    except RuntimeError as e:
        check(False, "", str(e))
    try:
        import iphone_backup_decrypt  # noqa: F401
        print("  ✅ encrypted-backup support installed")
    except ImportError:
        print("  ·  encrypted-backup support not in this Python (run.sh iphone uses the python-guard venv; "
              "run.sh setup installs it)")
    tool = shutil.which("idevicebackup2")
    print(("  ✅ idevicebackup2: " + tool) if tool else "  ·  idevicebackup2 missing (optional; Finder works too; run.sh setup)")
    print("Plan C · web linked device")
    web = os.path.join(STATE, "web")
    print(("  ✅ web runtime installed" if os.path.isdir(os.path.join(web, "node_modules")) else
           "  ·  web runtime not installed (run.sh setup)"))
    outd = os.path.join(web, "out")
    n = len([f for f in os.listdir(outd) if ".jsonl" in f]) if os.path.isdir(outd) else 0
    print("  %s %d history file(s) captured" % ("✅" if n else "· ", n))
    print("Archive")
    check(os.access(os.path.dirname(ARCHIVE), os.W_OK) or os.access(ARCHIVE, os.W_OK),
          "writable: %s" % ARCHIVE, "can't write %s (Full Disk Access / Documents permission)" % ARCHIVE)
    cfg = load_config(ARCHIVE)
    print("  primary Mac: %s (this Mac: %s)" % (cfg.get("primary") or "not set", host_id()))
    print("Google Drive copy")
    kind, dest = drive_destination(ARCHIVE)
    if kind == "desktop":
        print("  ✅ Google Drive for desktop → %s" % dest)
    else:
        rc = rclone_bin()
        name = dest.split(":", 1)[0]
        has_remote = bool(rc) and (name + ":") in subprocess.run(
            [rc, "listremotes"], capture_output=True, text=True).stdout.split()
        if has_remote:   # a remote whose browser sign-in never finished has no token
            show = subprocess.run([rc, "config", "show", name], capture_output=True, text=True).stdout
            has_remote = bool(re.search(r"^token = \S", show, re.M))
        print("  %s rclone remote → %s" % ("✅" if has_remote else "· ", dest) +
              ("" if has_remote else "   (easiest: open Google Drive for desktop and sign in; or run.sh drive-setup)"))
    last = os.path.join(STATE, "drive", "last-upload")
    if os.path.exists(last):
        print("  ✅ last upload %s" % open(last).read().strip())
    else:
        print("  ·  nothing uploaded yet")
    return 0 if ok else 1


def cmd_take_over(args):
    cfg = load_config(ARCHIVE)
    cfg["primary"] = host_id()
    save_config(ARCHIVE, cfg)
    print("This Mac (%s) is now the primary: it merges every Mac's drop and writes the archive." % host_id())
    return 0


def cmd_search(args):
    con = open_master()
    q = " ".join(args.query)
    try:
        rows = con.execute("SELECT t.sent_at, t.conversation, t.sender_name, t.text FROM messages_fts f "
                           "JOIN timeline t ON t.id = f.rowid WHERE messages_fts MATCH ? ORDER BY t.ts DESC LIMIT ?",
                           (q, args.limit)).fetchall()
    except sqlite3.OperationalError:
        rows = con.execute("SELECT sent_at, conversation, sender_name, text FROM timeline WHERE text LIKE ? "
                           "ORDER BY ts DESC LIMIT ?", ("%" + q + "%", args.limit)).fetchall()
    resolve_names(con)
    for r in rows:
        print("%s  %-28s %-18s %s" % (r[0][:16], (r[1] or "")[:28], (r[2] or "")[:18], (r[3] or "").replace("\n", " ")[:120]))
    print("(%d results)" % len(rows))
    return 0


def main(argv=None):
    global ARCHIVE
    ap = argparse.ArgumentParser(prog="whatsapp_sync.py", description=__doc__.split("\n")[0])
    ap.add_argument("--archive", help="archive folder (default %s)" % ARCHIVE)
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("run", help="Plan A: archive from WhatsApp for Mac")
    p.add_argument("--scheduled", action="store_true")
    p.add_argument("--no-render", action="store_true")
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("iphone", help="Plan B: archive the full history from an iPhone backup")
    p.add_argument("--backup-dir", help="a backup folder (…/Backup/<id>) or a folder of backups (external drive)")
    p.add_argument("--list", action="store_true", help="list backups and stop")
    p.add_argument("--no-media", action="store_true", help="text only (faster)")
    p.add_argument("--no-render", action="store_true")
    p.set_defaults(fn=cmd_iphone)
    p = sub.add_parser("web", help="Plan C: import history captured by web/history.mjs")
    p.add_argument("--dir")
    p.add_argument("--no-render", action="store_true")
    p.set_defaults(fn=cmd_web)
    p = sub.add_parser("import", help="Plan D: import 'Export chat' .zip/.txt files or a folder of them")
    p.add_argument("paths", nargs="+")
    p.add_argument("--me", action="append", help="your display name in exports (repeatable)")
    p.add_argument("--no-render", action="store_true")
    p.set_defaults(fn=cmd_import)
    sub.add_parser("render", help="re-render the archive from the local database").set_defaults(fn=cmd_render)
    p = sub.add_parser("drive", help="refresh the compact Google Drive copy and upload it (rclone)")
    p.add_argument("--build-only", action="store_true", help="build the local compact copy, don't upload")
    p.set_defaults(fn=cmd_drive)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    sub.add_parser("doctor").set_defaults(fn=cmd_doctor)
    sub.add_parser("take-over", help="make this Mac the primary").set_defaults(fn=cmd_take_over)
    p = sub.add_parser("search", help="full-text search the archive")
    p.add_argument("query", nargs="+")
    p.add_argument("--limit", type=int, default=40)
    p.set_defaults(fn=cmd_search)
    args = ap.parse_args(argv)
    if args.archive:
        ARCHIVE = os.path.abspath(os.path.expanduser(args.archive))
    os.makedirs(STATE, exist_ok=True)
    if not getattr(args, "fn", None):
        ap.print_help()
        return 64
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
