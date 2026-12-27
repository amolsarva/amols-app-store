#!/usr/bin/env python3
"""End-to-end test on a synthetic Messages database (no real data, no Full Disk Access needed).

    python3 imessage-sync/tests/test_sync.py
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SYNC = HERE.parent / "imessage_sync.py"
NS = 1_000_000_000


def make_chat_db(path: Path, attachment: Path):
    c = sqlite3.connect(path)
    c.executescript("""
    CREATE TABLE handle(ROWID INTEGER PRIMARY KEY, id TEXT, service TEXT);
    CREATE TABLE chat(ROWID INTEGER PRIMARY KEY, guid TEXT, style INTEGER, chat_identifier TEXT,
                      service_name TEXT, display_name TEXT);
    CREATE TABLE message(ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, attributedBody BLOB,
                         handle_id INTEGER, service TEXT, date INTEGER, is_from_me INTEGER,
                         item_type INTEGER DEFAULT 0, associated_message_guid TEXT,
                         associated_message_type INTEGER DEFAULT 0, date_edited INTEGER DEFAULT 0,
                         date_retracted INTEGER DEFAULT 0, thread_originator_guid TEXT);
    CREATE TABLE chat_handle_join(chat_id INTEGER, handle_id INTEGER);
    CREATE TABLE chat_message_join(chat_id INTEGER, message_id INTEGER);
    CREATE TABLE attachment(ROWID INTEGER PRIMARY KEY, guid TEXT, filename TEXT, transfer_name TEXT,
                            mime_type TEXT, uti TEXT, total_bytes INTEGER, hide_attachment INTEGER DEFAULT 0);
    CREATE TABLE message_attachment_join(message_id INTEGER, attachment_id INTEGER);
    """)
    c.executemany("INSERT INTO handle VALUES (?,?,?)", [(1, "+15551230001", "iMessage"), (2, "friend@example.com", "iMessage"),
                                                        (3, "12345", "SMS"), (4, "pat.example@icloud.com", "iMessage")])
    c.executemany("INSERT INTO chat VALUES (?,?,?,?,?,?)", [
        (1, "iMessage;-;+15551230001", 45, "+15551230001", "iMessage", None),
        (2, "iMessage;+;chat1", 43, "chat1", "iMessage", "Book club"),
        (3, "SMS;-;12345", 45, "12345", "SMS", None),
        (4, "iMessage;-;pat.example@icloud.com", 45, "pat.example@icloud.com", "iMessage", None)])
    c.executemany("INSERT INTO chat_handle_join VALUES (?,?)", [(1, 1), (2, 1), (2, 2), (3, 3), (4, 4)])
    base = 800_000_000 * NS  # 2026-05-08
    msgs = [
        (1, "m1", "Hello there", 1, base, 0, 1),
        (2, "m2", "Hi! Dinner Friday?", 0, base + 60 * NS, 1, 1),
        (3, "m3", "Welcome to book club", 2, base + 3600 * NS, 0, 2),
        (4, "m4", "Your code is 123456", 3, base + 7200 * NS, 0, 3),
        (5, "m5", "", 1, base + 86400 * NS, 0, 1),  # photo only
    ]
    for rowid, guid, text, h, date, me, chat in msgs:
        c.execute("INSERT INTO message(ROWID,guid,text,handle_id,service,date,is_from_me) VALUES (?,?,?,?,?,?,?)",
                  (rowid, guid, text, h, "iMessage", date, me))
        c.execute("INSERT INTO chat_message_join VALUES (?,?)", (chat, rowid))
    c.execute("""INSERT INTO message(ROWID,guid,text,handle_id,service,date,is_from_me,associated_message_guid,
                 associated_message_type) VALUES (6,'m6','Loved “Hello there”',0,'iMessage',?,1,'p:0/m1',2000)""",
              (base + 120 * NS,))
    c.execute("INSERT INTO chat_message_join VALUES (1,6)")
    c.execute("INSERT INTO message(ROWID,guid,text,handle_id,service,date,is_from_me) VALUES (7,'m7','From the email chat',4,'iMessage',?,0)",
              (base + 9000 * NS,))
    c.execute("INSERT INTO chat_message_join VALUES (4,7)")
    c.execute("INSERT INTO attachment VALUES (1,'a1',?,'beach.png','image/png','public.png',?,0)",
              (str(attachment), attachment.stat().st_size))
    c.execute("INSERT INTO message_attachment_join VALUES (5,1)")
    c.commit()
    c.close()


def sync(env, *args):
    r = subprocess.run([sys.executable, str(SYNC), *args], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def test_migration():
    """A master database from before the `source` column existed must be upgraded in place, keeping its rows."""
    import importlib, re as _re
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["IMESSAGE_SYNC_STATE"] = tmp
        sys.path.insert(0, str(SYNC.parent))
        m = importlib.import_module("imessage_sync")
        importlib.reload(m)
        old_schema = m.SCHEMA.replace("source TEXT);", ");").replace(",\n         COALESCE(m.source, 'messages-app') AS source", "")
        old_schema = _re.sub(r",\n  \);.*", ");", old_schema)
        con = sqlite3.connect(Path(tmp) / "archive.db")
        con.executescript(old_schema)
        assert "source" not in m.columns(con, "messages")
        con.execute("INSERT INTO messages(guid, text) VALUES ('g1','kept me')")
        con.commit(); con.close()
        con = m.open_master()
        assert "source" in m.columns(con, "messages")
        assert con.execute("SELECT guid, text, source FROM timeline WHERE guid='g1'").fetchone() == ("g1", "kept me", "messages-app") \
            or con.execute("SELECT guid, text, source FROM messages WHERE guid='g1'").fetchone() == ("g1", "kept me", None)
        con.close()


def test_contribute():
    """Another Mac still has old messages the archive lacks: contribute, then the primary adds them, once."""
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        img = t / "p.png"
        subprocess.run(["sips", "-s", "format", "png", "/System/Library/CoreServices/CoreTypes.bundle/Contents/Resources/GenericDocumentIcon.icns",
                        "--out", str(img)], capture_output=True)
        cfg = t / "archive/_sync/config.json"
        cfg.parent.mkdir(parents=True)
        names = {"name_overrides": {"+15551230001": "Pat Example"}}
        cfg.write_text(json.dumps(names))
        make_chat_db(t / "a.db", img)
        make_chat_db(t / "b.db", img)
        c = sqlite3.connect(t / "b.db")          # the other Mac: older history, a chat of its own, and one that is newer
        base = 790_000_000 * NS
        c.execute("INSERT INTO handle VALUES (9,'+15559990000','iMessage')")
        c.execute("INSERT INTO chat VALUES (9,'iMessage;-;+15559990000',45,'+15559990000','iMessage',NULL)")
        c.execute("INSERT INTO chat_handle_join VALUES (9,9)")
        c.execute("INSERT INTO chat VALUES (10,'SMS;-;+15551230001',45,'+15551230001','SMS',NULL)")   # same person, new chat id
        c.execute("INSERT INTO chat_handle_join VALUES (10,1)")
        for rowid, guid, text, h, date, chat in ((20, "old1", "An old zebra", 1, base, 1), (21, "old2", "Only on this Mac", 9, base + NS, 9),
                                                 (22, "old3", "", 1, base + 2 * NS, 10), (23, "newer", "Tomorrow", 1, 900_000_000 * NS, 1),
                                                 (24, "m1-again", "Hello there", 1, 800_000_000 * NS, 1)):
            c.execute("INSERT INTO message(ROWID,guid,text,handle_id,service,date,is_from_me) VALUES (?,?,?,?,'iMessage',?,0)", (rowid, guid, text, h, date))
            c.execute("INSERT INTO chat_message_join VALUES (?,?)", (chat, rowid))
        c.execute("INSERT INTO attachment VALUES (5,'olda',?,'old.png','image/png','public.png',10,0)", (str(img),))
        c.execute("INSERT INTO attachment VALUES (6,'oldb','/nowhere/x.png','x.png','image/png','public.png',10,0)")
        c.executemany("INSERT INTO message_attachment_join VALUES (22,?)", [(5,), (6,)])
        c.commit()
        c.close()
        base_env = dict(os.environ, IMESSAGE_SYNC_ARCHIVE=str(t / "archive"), IMESSAGE_SYNC_ADDRESSBOOK=str(t / "nobook"), IMESSAGE_SYNC_NO_NOTIFY="1")
        a = dict(base_env, IMESSAGE_SYNC_CHAT_DB=str(t / "a.db"), IMESSAGE_SYNC_STATE=str(t / "sa"))
        b = dict(base_env, IMESSAGE_SYNC_CHAT_DB=str(t / "b.db"), IMESSAGE_SYNC_STATE=str(t / "sb"))
        rows = lambda q: sqlite3.connect(t / "archive/messages.db").execute(q).fetchall()
        sync(a, "run", "--force")
        before = rows("SELECT guid, chat_guid, sent_at, text, sender_name, updated_at FROM messages ORDER BY guid")
        cfg.write_text(json.dumps(dict(names, primary_host="Other-Mac:x")))
        assert "3 messages in 3 conversations" in sync(b, "contribute", "--dry-run") and not (t / "archive/_sync/drops").exists()
        cfg.write_text(json.dumps({"primary_host": "Other-Mac:x", "name_overrides": {"+15551230001": "Patty (work)"}}))   # another name there
        sync(b, "contribute")
        drop = next((t / "archive/_sync/drops").glob("*.db"))
        cfg.write_text(json.dumps(names))
        good = drop.read_bytes()
        drop.write_bytes(good[:len(good) // 2])   # half-synced by iCloud: nothing added, the run carries on
        assert "✓ done" in sync(a, "run", "--force") and len(rows("SELECT 1 FROM messages")) == len(before)
        drop.write_bytes(good)
        for _ in range(2):                        # the second run must not add anything again
            sync(a, "run", "--force")
            assert rows("SELECT guid FROM messages WHERE source LIKE 'mac:%' ORDER BY guid") == [("old1",), ("old2",), ("old3",)]
        assert rows("SELECT guid, chat_guid, sent_at, text, sender_name, updated_at FROM messages WHERE source IS NULL ORDER BY guid") == before
        assert sorted(rows("SELECT guid, status FROM attachments WHERE guid LIKE 'old%'")) == [("olda", "done"), ("oldb", "gave_up")]
        assert rows("SELECT COUNT(*) FROM messages_fts WHERE messages_fts MATCH 'zebra'") == [(1,)]
        month = next((t / "archive/conversations/people/Pat Example").glob("2026-01.md")).read_text()
        assert "An old zebra" in month and "[photo: old.png](" in month, month
        assert rows("SELECT message_count FROM conversations WHERE chat_guid='iMessage;-;+15559990000'") == [(1,)]
        assert list((t / "sa").glob("archive-before-*.db"))
        cfg.write_text(json.dumps(dict(names, primary_host="Other-Mac:x")))
        assert "already has everything" in sync(b, "contribute")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        img = t / "beach.png"
        subprocess.run(["sips", "-s", "format", "png", "-z", "3000", "4000",
                        "/System/Library/Desktop Pictures/.thumbnails/Sonoma.heic", "--out", str(img)],
                       capture_output=True)
        if not img.exists():  # any image will do
            subprocess.run(["sips", "-s", "format", "png", "/System/Library/CoreServices/CoreTypes.bundle/Contents/Resources/GenericDocumentIcon.icns",
                            "--out", str(img)], capture_output=True)
        make_chat_db(t / "chat.db", img)
        (t / "archive" / "_sync").mkdir(parents=True)
        (t / "archive" / "_sync" / "config.json").write_text(json.dumps({"name_overrides": {"+1 (555) 123-0001": "Pat Example", "pat.example@icloud.com": "pat example"}}))
        env = dict(os.environ, IMESSAGE_SYNC_CHAT_DB=str(t / "chat.db"), IMESSAGE_SYNC_ARCHIVE=str(t / "archive"),
                   IMESSAGE_SYNC_STATE=str(t / "state"), IMESSAGE_SYNC_ADDRESSBOOK=str(t / "nobook"),
                   IMESSAGE_SYNC_NO_NOTIFY="1")
        out = sync(env, "run", "--force")
        a = t / "archive"
        assert "✓ done" in out, out
        month = a / "conversations/people/Pat Example/2026-05.md"
        assert month.exists(), sorted(str(p) for p in a.rglob("*.md"))
        text = month.read_text()
        assert "Hi! Dinner Friday?" in text and "reacted ❤️" in text and "[photo: beach.png](" in text, text
        assert (a / "conversations/services/12345").exists()
        # Same person, two chats, names differing only in capitalisation -> ONE folder (macOS folders are case-insensitive).
        people = [d.name for d in (a / "conversations/people").iterdir()]
        assert [x.lower() for x in people].count("pat example") == 1, people
        assert "From the email chat" in month.read_text() and "Hi! Dinner Friday?" in month.read_text(), "both chats must share the month file"
        folders = {r[0] for r in sqlite3.connect(a / "messages.db").execute("SELECT folder FROM conversations WHERE message_count>0")}
        assert len({f.lower() for f in folders}) == len(folders), folders
        assert any((a / "conversations/groups").glob("Book club (*)/2026-05.md"))
        photos = list((a / "media/photos").rglob("*.jpg"))
        assert photos, "photo not archived"
        w = subprocess.run(["sips", "-g", "pixelWidth", str(photos[0])], capture_output=True, text=True).stdout
        assert int(w.split()[-1]) <= 2048, w
        db = sqlite3.connect(a / "messages.db")
        hits = db.execute("SELECT t.text FROM messages_fts f JOIN timeline t ON t.id=f.rowid "
                          "WHERE messages_fts MATCH 'dinner'").fetchall()
        assert hits == [("Hi! Dinner Friday?",)], hits
        assert (a / "INDEX.md").exists() and list((a / "days").rglob("*.md"))
        status = json.loads((a / "_sync/status.json").read_text())
        assert status["runs"][-1]["result"] in ("ok", "warning") and "error" not in status["runs"][-1], status["runs"][-1]
        # Incremental: nothing new on the second run; an edit is picked up.
        out = sync(env, "run", "--force")
        assert '"new": 0' in out, out
        c = sqlite3.connect(t / "chat.db")
        c.execute("UPDATE message SET text='Hello there!!', date_edited=date WHERE guid='m1'")
        c.execute("UPDATE message SET date=? WHERE guid='m1'", (int((__import__('time').time() - 978307200) * NS),))
        c.commit()
        out = sync(env, "run", "--force")
        assert '"changed": 1' in out, out
        # Deleting from Messages never deletes from the archive.
        c.execute("DELETE FROM message WHERE guid='m2'")
        c.commit()
        sync(env, "run", "--force")
        assert sqlite3.connect(a / "messages.db").execute("SELECT COUNT(*) FROM messages WHERE guid='m2'").fetchone()[0] == 1
        # Missing Full Disk Access → failed run with a fix, exit 1.
        env2 = dict(env, IMESSAGE_SYNC_CHAT_DB=str(t / "missing.db"))
        r = subprocess.run([sys.executable, str(SYNC), "run", "--force"], env=env2, capture_output=True, text=True)
        assert r.returncode == 1 and "Full Disk Access" in r.stdout, r.stdout
    test_migration()
    test_contribute()
    print("all imessage-sync tests passed")


if __name__ == "__main__":
    main()
