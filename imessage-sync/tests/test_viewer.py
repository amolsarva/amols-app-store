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
    c.commit()
    c.close()


def main():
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
                   WHATSAPP_SYNC_STATE=str(t / "wstate"), WHATSAPP_SYNC_ARCHIVE=str(t / "wa"))
        p = subprocess.Popen([sys.executable, str(ROOT / "imessage_viewer.py")], env=env, stdout=subprocess.DEVNULL)

        def get(path, **headers):
            try:
                r = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers), timeout=5)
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
            assert get("/", Host="evil.example")[0] == 403
            assert get("/api/conversations", **{"Sec-Fetch-Site": "cross-site"})[0] == 403
        finally:
            p.terminate()
            p.wait()
    print("all viewer tests passed")


if __name__ == "__main__":
    main()
