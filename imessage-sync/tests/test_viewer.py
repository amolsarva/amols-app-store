#!/usr/bin/env python3
"""End-to-end test of the message viewer on a made-up archive (no real data).

    python3 imessage-sync/tests/test_viewer.py
"""
import importlib.util
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import imessage_sync  # noqa: E402


def make_db(path: Path):
    c = sqlite3.connect(path)
    c.executescript(imessage_sync.SCHEMA)
    for guid, name, kind, folder in (("c1", "Pat Example", "person", "people/Pat Example"),
                                     ("c2", "Pat Example", "person", "people/Pat Example"),
                                     ("g1", "Book club", "group", "groups/Book club (1)")):
        c.execute("INSERT INTO conversations(chat_guid,chat_identifier,name,kind,participants,folder) VALUES(?,?,?,?,?,?)",
                  (guid, "+15551230001", name, kind, json.dumps([{"handle": "+15551230001", "name": name}]), folder))
    for i in range(300):  # several messages share a timestamp on purpose
        c.execute("INSERT INTO messages(guid,chat_guid,sent_at,sent_ns,is_from_me,sender_name,text) VALUES(?,?,?,?,?,?,?)",
                  (f"m{i}", "c1" if i % 2 else "c2", f"2026-05-{1 + i // 30:02d}T10:{i % 60:02d}:00-04:00", 1000 + i // 4, i % 3 == 0, "Pat", f"note {i}"))
    c.execute("INSERT INTO messages(guid,chat_guid,sent_at,sent_ns,is_from_me,sender_name,text,attachment_count) "
              "VALUES('g','g1','2026-06-01T09:00:00-04:00',9000,0,'Sam','Dinner \"tonight\"? ￼',2)")
    c.execute("INSERT INTO messages(guid,chat_guid,sent_at,sent_ns,is_from_me,sender_name,text,reaction,reaction_to_guid) "
              "VALUES('r','g1','2026-06-01T09:01:00-04:00',9001,1,'Me','Loved','❤️','g')")
    c.execute("INSERT INTO messages(guid,sent_at,sent_ns,is_from_me,sender_name,text) VALUES('x','2026-01-01T09:00:00-05:00',1,0,'Lee','orphan')")
    c.execute("INSERT INTO attachments(guid,message_guid,name,kind,status,archive_path) VALUES('a','g','p.jpg','photos','done','media/photos/p.jpg')")
    c.execute("INSERT INTO attachments(guid,message_guid,name,kind,status) VALUES('b','g','v.mov','videos','missing')")
    c.commit()
    c.close()


def make_whatsapp(path: Path):
    spec = importlib.util.spec_from_file_location("whatsapp_sync", ROOT.parent / "whatsapp-sync/whatsapp_sync.py")
    wa = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wa)
    c = sqlite3.connect(path)
    c.executescript(wa.SCHEMA)
    c.executescript(wa.FTS)
    c.execute("INSERT INTO chats(jid,kind,name,phone,person_key) VALUES('1@s','person','Ana','+15551230009','ana'),('9@lid','person','Ana',NULL,'ana')")
    for i, (chat, typ, text, media) in enumerate((("1@s", "text", "bonjour", None), ("9@lid", "photo", None, "p"), ("1@s", "system", None, None))):
        c.execute("INSERT INTO messages(uid,chat_jid,ts,sent_at,from_me,sender_name,type,text,media_id) VALUES(?,?,?,?,0,'Ana',?,?,?)",
                  (f"id:{i}", chat, 2_000_000_000 + i, f"2033-05-18T03:33:2{i}", typ, text, media))
    c.execute("INSERT INTO media(id,message_uid,kind,orig_name,archive_path,status) VALUES('p','id:1','photos','w.jpg','media/photos/w.jpg','done')")
    c.execute("INSERT INTO runs(host,source,ok,note) VALUES(?,'mac',1,?)", (imessage_sync.host(), json.dumps({"seen": 77})))
    c.commit()
    c.close()


def test_icloud_stall():
    """A newer shared archive that iCloud hasn't delivered must not hold up, or hide, what is already here."""
    import imessage_viewer as v
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        (t / "archive").mkdir()
        a = v.Archive("imessage", "imessage", 0, 1e9)
        a.state, a.root = t, t / "archive"
        a.master, a.shared, a.cache = t / "archive.db", t / "archive/messages.db", t / "viewer-cache.db"
        make_db(a.shared)
        real, away = v.evicted, [True]
        v.evicted = lambda p: away[0]
        v.subprocess = type("NoBrctl", (), {"run": staticmethod(lambda *a, **k: None), "SubprocessError": subprocess.SubprocessError})
        try:
            make_db(a.master)
            os.utime(a.master, (1e9, 1e9))
            t0 = time.monotonic()
            assert len(a.conversations()["conversations"]) == 3 and a.behind() and time.monotonic() - t0 < 4
            assert a.database() == a.master and a.progress()["stage"] == "downloading"
            away[0] = False                      # iCloud delivers: the new copy takes over by itself
            a.fetching.join(10)
            assert a.database() == a.cache and not a.behind()
        finally:
            v.evicted, v.subprocess = real, subprocess


def test_future_date_and_name():
    """A message dated in the future (Send Later) must not hide newer ones, and the Mac's name must match the syncs'."""
    import imessage_viewer as v
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        (t / "archive").mkdir()
        make_db(t / "archive/messages.db")
        now = int((time.time() - v.APPLE_EPOCH) * 1e9)
        c = sqlite3.connect(t / "archive/messages.db")
        row = dict(zip([d[1] for d in c.execute("PRAGMA table_info(messages)")], c.execute("SELECT * FROM messages WHERE reaction IS NULL LIMIT 1").fetchone()))
        for guid, ns, at in (("recent", now - 10**12, "recent"), ("later", now + 10**15, "future")):
            r = dict(row, guid=guid, sent_ns=ns, sent_at=at)
            r.pop("id", None)
            c.execute(f"INSERT INTO messages({','.join(r)}) VALUES({','.join('?' * len(r))})", list(r.values()))
        c.commit()
        c.close()
        c = sqlite3.connect(t / "chat.db")
        c.execute("CREATE TABLE message(guid TEXT, date INTEGER, associated_message_type INTEGER, item_type INTEGER, is_from_me INTEGER, is_sent INTEGER, error INTEGER)")
        c.execute("INSERT INTO message VALUES('fresh',?,0,0,0,0,0),('unsent',?,0,0,1,0,22)", (now - 10**11, now - 10**13))
        c.commit()
        c.close()
        a = v.Archive("imessage", "imessage", v.APPLE_EPOCH, 1e9)
        a.state, a.root, a.master, a.shared, a.cache = t, t / "archive", t / "archive.db", t / "archive/messages.db", t / "viewer-cache.db"
        apps, chat, gethost = v.APPS, v.CHAT_DB, socket.gethostname
        v.APPS, v.CHAT_DB = {"imessage": a}, t / "chat.db"
        socket.gethostname = lambda: "some-dhcp-name"
        try:
            a.database()
            if a.fetching:
                a.fetching.join(10)
            assert a.conversations()["newest"] == "recent"
            out = v.Machines.count_here()
            im = out["apps"]["imessage"]
            assert (im["newest"], im["waiting"], im["missing"]) == ("recent", 1, 0), im
            assert out["host"] == imessage_sync.host().split(".")[0], out["host"]
        finally:
            v.APPS, v.CHAT_DB, socket.gethostname = apps, chat, gethost


def test_results_page():
    with tempfile.TemporaryDirectory() as t:
        old, imessage_sync.ARCHIVE = imessage_sync.ARCHIVE, Path(t) / "imessage-backups/archive"
        try:
            assert "WhatsApp" not in imessage_sync.render_status_html({"runs": [{"result": "ok"}]})
            wa = Path(t) / "whatsapp-backups/archive/_sync"
            wa.mkdir(parents=True)
            (wa / "status.json").write_text(json.dumps({"messages": 4321, "generated": "2026-05-01T10:00:00", "media": {"done": 5, "missing": 1},
                                                        "runs": [{"ok": 1, "finished": "2026-05-01T10:00:00", "host": "<b>x", "new_messages": 7}]}))
            page = imessage_sync.render_status_html({"runs": [{"result": "ok"}]})
            assert "4321" in page and "?app=whatsapp" in page and "&lt;b&gt;x" in page and 'id="browse"' in page
        finally:
            imessage_sync.ARCHIVE = old


def main():
    test_icloud_stall()
    test_future_date_and_name()
    test_results_page()
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        (t / "archive/media/photos").mkdir(parents=True)
        (t / "archive/media/photos/p.jpg").write_bytes(b"0123456789")
        make_db(t / "archive/messages.db")
        (t / "wa/media/photos").mkdir(parents=True)
        (t / "wa/media/photos/w.jpg").write_bytes(b"wphoto")
        make_whatsapp(t / "wa/messages.db")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        env = dict(os.environ, IMESSAGE_SYNC_STATE=str(t / "state"), IMESSAGE_SYNC_ARCHIVE=str(t / "archive"), IMESSAGE_VIEWER_PORT=str(port),
                   WHATSAPP_SYNC_STATE=str(t / "wstate"), WHATSAPP_SYNC_ARCHIVE=str(t / "wa"),
                   IMESSAGE_VIEWER_OPEN="/usr/bin/true",
                   IMESSAGE_SYNC_CHAT_DB=str(t / "chat.db"))
        (t / "archive/_sync").mkdir()
        (t / "archive/_sync/status.json").write_text(json.dumps({"primary": "Other-Mac:x", "last_success": "2026-06-01T02:00:00", "totals": {"messages": 302},
            "runs": [{"stages": {"snapshot": {"messages_in_messages_app": 50}}}]}))
        c = sqlite3.connect(t / "chat.db")
        c.execute("CREATE TABLE message(guid TEXT, date INTEGER, associated_message_type INTEGER, item_type INTEGER, is_from_me INTEGER, is_sent INTEGER, error INTEGER)")
        c.executemany("INSERT INTO message VALUES(?,?,0,0,0,0,0)", [("m1", 1000), ("lost", 1001), ("fresh", 99999)])
        c.commit()
        c.close()
        p = subprocess.Popen([sys.executable, str(ROOT / "imessage_viewer.py")], env=env, stdout=subprocess.DEVNULL)

        def get(path, method="GET", **headers):
            try:
                r = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers, method=method), timeout=5)
                return r.status, r.read(), r.headers
            except urllib.error.HTTPError as e:
                return e.code, e.read(), e.headers

        api = lambda path, **q: json.loads(get(f"/api/{path}?{urllib.parse.urlencode(q)}")[1])
        try:
            for _ in range(50):
                try:
                    get("/api/health")
                    break
                except urllib.error.URLError:
                    time.sleep(0.1)
            status, page, h = get("/")
            assert status == 200 and b"<title>Messages</title>" in page and "sha256-" in h["Content-Security-Policy"]
            convs = api("conversations")["conversations"]
            assert (convs[0]["app"], convs[0]["folder"], convs[0]["preview"]) == ("whatsapp", "ana", "Attachment"), convs[0]
            wa = api("messages", app="whatsapp", folder="ana")["messages"]   # two ids merged, empty system event left out
            assert [(m["text"], len(m["atts"])) for m in wa] == [("bonjour", 0), ("", 1)], wa
            assert api("search", q="bonj")["results"][0]["app"] == "whatsapp" and not api("search", q="bonj", app="imessage")["results"]
            assert get("/files/whatsapp/media/photos/w.jpg")[1] == b"wphoto" and get("/files/imessage/media/photos/w.jpg")[0] == 404
            convs = convs[1:]
            assert [c["folder"] for c in convs] == ["groups/Book club (1)", "people/Pat Example", "~unfiled"], convs
            assert convs[0]["preview"] == 'Dinner "tonight"?'
            seen, before = [], None
            while True:  # both chats of one person, merged, every message exactly once
                r = api("messages", folder="people/Pat Example", **({"before": before} if before else {}))
                seen = [m["text"] for m in r["messages"]] + seen
                if not r["older"]:
                    break
                before = f"{r['messages'][0]['ns']},{r['messages'][0]['id']}"
            assert len(seen) == 300 and len(set(seen)) == 300
            m = api("messages", folder="groups/Book club (1)")["messages"][0]
            assert m["reactions"] == [["❤️", "Me"]] and [a["path"] for a in m["atts"]] == ["media/photos/p.jpg", None], m
            hit = api("search", q='dinn')["results"][0]
            assert api("messages", folder=hit["folder"], around=hit["id"])["focus"] == hit["id"]
            assert api("search", q='"*( zebra')["results"] == []
            assert get("/files/imessage/media/photos/p.jpg", Range="bytes=2-4")[:2] == (206, b"234")
            assert get("/files/imessage/media/photos/p.jpg", Range="bytes=50-")[0] == 416
            assert get("/files/imessage/media/%2e%2e/messages.db")[0] == 404
            assert [(x["app"], x["stage"]) for x in api("progress")["apps"]] == [("imessage", "ready"), ("whatsapp", "ready")]
            r = api("machines")
            me, other = r["macs"]
            assert me["here"] and other["host"] == "Other-Mac" and other["partial"] and other["archives"] == ["imessage"], r
            assert {k: me["apps"]["imessage"][k] for k in ("app", "missing", "waiting", "copy")} == {"app": 3, "missing": 1, "waiting": 1, "copy": 302}, r
            assert me["apps"]["whatsapp"]["app"] == 77 and me["apps"]["whatsapp"]["copy"] == 3 and r["total"]["imessage"] == 302 and r["shared"] == {"imessage": 302, "whatsapp": None}
            assert len(list((t / "archive/_sync/machines").glob("*.json"))) == 1
            f = next((t / "archive/_sync/machines").glob("*.json"))
            f.unlink()
            subprocess.run([sys.executable, str(ROOT / "imessage_viewer.py"), "--count"], env=env, check=True, timeout=20)
            assert json.loads(f.read_text())["apps"]["imessage"]["missing"] == 1
            mine = {"Sec-Fetch-Site": "same-origin"}
            assert get("/api/reveal?app=whatsapp", "POST", **mine)[0] == 200
            assert get("/api/reveal?app=/etc", "POST", **mine)[0] == 404 and get("/api/reveal?app=whatsapp", **mine)[0] == 404
            assert get("/api/reveal?app=whatsapp", "POST")[0] == 403   # another program or site
            assert get("/api/reveal?app=whatsapp", "POST", **{"Sec-Fetch-Site": "cross-site"})[0] == 403
            assert get("/", Host="evil.example")[0] == 403
            assert get("/api/conversations", **{"Sec-Fetch-Site": "cross-site"})[0] == 403
        finally:
            p.terminate()
            p.wait()
    print("all viewer tests passed")


if __name__ == "__main__":
    main()
