"""Tests for whatsapp_sync.py with synthetic fixtures (no real data).

Run:  python3 -m unittest discover -s tests   (from the whatsapp-sync folder)
"""
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import whatsapp_sync as ws  # noqa: E402

APPLE = ws.APPLE_EPOCH
T0 = 1764000000  # 2025-11-24


def make_chatstorage(path, extra_msgs=()):
    c = sqlite3.connect(path)
    c.executescript("""
    CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT, ZPARTNERNAME TEXT, ZSESSIONTYPE INT);
    CREATE TABLE ZWAGROUPMEMBER (Z_PK INTEGER PRIMARY KEY, ZMEMBERJID TEXT, ZCONTACTNAME TEXT, ZFIRSTNAME TEXT);
    CREATE TABLE ZWAPROFILEPUSHNAME (Z_PK INTEGER PRIMARY KEY, ZJID TEXT, ZPUSHNAME TEXT);
    CREATE TABLE ZWAMEDIAITEM (Z_PK INTEGER PRIMARY KEY, ZMEDIALOCALPATH TEXT, ZTITLE TEXT, ZFILESIZE INT,
      ZLATITUDE REAL, ZLONGITUDE REAL, ZVCARDNAME TEXT, ZMEDIAURL TEXT);
    CREATE TABLE ZWAMESSAGE (Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INT, ZGROUPMEMBER INT, ZMEDIAITEM INT,
      ZMESSAGEDATE REAL, ZISFROMME INT, ZFROMJID TEXT, ZTOJID TEXT, ZMESSAGETYPE INT, ZTEXT TEXT, ZSTANZAID TEXT,
      ZPUSHNAME TEXT, ZSTARRED INT, ZGROUPEVENTTYPE INT);
    """)
    c.execute("INSERT INTO ZWACHATSESSION VALUES (1, '111@lid', 'Alice Example', 0)")
    c.execute("INSERT INTO ZWACHATSESSION VALUES (2, '999@g.us', 'Book Club', 1)")
    c.execute("INSERT INTO ZWAGROUPMEMBER VALUES (1, '222@lid', NULL, '+CgAQ2fnB')")  # base64 junk first name
    c.execute("INSERT INTO ZWAPROFILEPUSHNAME VALUES (1, '222@lid', 'Bobby')")
    c.execute("INSERT INTO ZWAMEDIAITEM VALUES (1, 'Media/111@lid/a/b/pic.jpg', 'sunset', 3, NULL, NULL, NULL, NULL)")
    c.execute("INSERT INTO ZWAMEDIAITEM VALUES (2, NULL, NULL, NULL, 40.7, -73.9, NULL, NULL)")
    rows = [
        (1, 1, None, None, T0 - APPLE, 0, '111@lid', None, 0, 'hello there', 'AAA1', None, 0, 0),
        (2, 1, None, None, T0 - APPLE + 60, 1, None, '111@lid', 0, 'hi Alice', 'AAA2', None, 1, 0),
        (3, 1, None, 1, T0 - APPLE + 120, 0, '111@lid', None, 1, None, 'AAA3', None, 0, 0),
        (4, 2, 1, None, T0 - APPLE + 180, 0, '999@g.us', None, 0, 'group hello', 'GGG1', 'CgVCb2JieRAB', 0, 0),
        (5, 2, None, None, T0 - APPLE + 200, 0, '999@g.us', None, 6, None, 'GGG2', None, 0, 2),
        (6, 1, None, 2, T0 - APPLE + 240, 0, '111@lid', None, 5, None, 'AAA4', None, 0, 0),
    ] + list(extra_msgs)
    c.executemany("INSERT INTO ZWAMESSAGE VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    c.commit()
    c.close()


def make_lid(path):
    c = sqlite3.connect(path)
    c.executescript("""CREATE TABLE ZWAZACCOUNT (Z_PK INTEGER PRIMARY KEY, ZIDENTIFIER TEXT, ZPHONENUMBER TEXT,
                       ZDISPLAYNAME TEXT);
                       CREATE TABLE ZWAPHONENUMBERLIDPAIR (Z_PK INTEGER PRIMARY KEY, ZLID TEXT, ZPHONENUMBER TEXT);""")
    c.execute("INSERT INTO ZWAZACCOUNT VALUES (1, '111@lid', '15550001111', '+1∙∙∙∙∙∙∙∙11')")
    c.execute("INSERT INTO ZWAZACCOUNT VALUES (2, '222@lid', '15550002222', NULL)")
    c.commit()
    c.close()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="wa-test-")
        self.archive = os.path.join(self.tmp, "archive")
        os.makedirs(self.archive)
        self.state = os.path.join(self.tmp, "state")
        os.makedirs(self.state)
        ws.STATE = self.state
        ws.MASTER = os.path.join(self.state, "archive.db")
        ws.ARCHIVE = self.archive
        self.con = ws.open_master(ws.MASTER)

    def tearDown(self):
        self.con.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def read(self, rel):
        with open(os.path.join(self.archive, rel), encoding="utf-8") as f:
            return f.read()


class TestHelpers(Base):
    def test_decode_push(self):
        self.assertEqual(ws.decode_push("CgVCb2JieRAB"), "Bobby")
        self.assertIsNone(ws.decode_push("IAE="))
        self.assertEqual(ws.decode_push("Plain Name"), "Plain Name")

    def test_junk_names(self):
        for bad in ("+CgAQ2fnB", "+1∙∙∙∙∙40", "+GLrcgdgG", "IAE="):
            self.assertTrue(ws.junk_name(bad), bad)
        for good in ("Alice Example", "Ben", "~Bobby", "+15551234567", "Zed* Example"):
            self.assertFalse(ws.junk_name(good), good)

    def test_safe_name_strips_bidi(self):
        self.assertEqual(ws.safe_name("‪+1 (555) 000‑1111‬"), "+1 (555) 000-1111")


class TestPlanAB(Base):
    def ingest(self, cs_dir):
        names = ws.Names()
        names.load_lid(os.path.join(cs_dir, "LID.sqlite"))
        media_root = os.path.join(cs_dir, "Message")
        res = ws.ingest_chatstorage(self.con, os.path.join(cs_dir, "ChatStorage.sqlite"), names, "mac:test",
                                    self.archive, lambda rel: os.path.join(media_root, rel)
                                    if os.path.isfile(os.path.join(media_root, rel)) else None)
        return res

    def fixture(self):
        d = os.path.join(self.tmp, "wa")
        os.makedirs(os.path.join(d, "Message", "Media", "111@lid", "a", "b"))
        with open(os.path.join(d, "Message", "Media", "111@lid", "a", "b", "pic.jpg"), "wb") as f:
            f.write(b"\xff\xd8jpg")
        make_chatstorage(os.path.join(d, "ChatStorage.sqlite"))
        make_lid(os.path.join(d, "LID.sqlite"))
        return d

    def test_ingest_render_idempotent(self):
        d = self.fixture()
        res = self.ingest(d)
        self.assertEqual(res["new"], 6)
        self.assertEqual(res["media_copied"], 1)
        out = ws.render(self.con, self.archive)
        self.assertEqual(out["messages"], 6)
        month = self.read("conversations/people/Alice Example/2025-11.md")
        self.assertIn("hello there", month)
        self.assertIn("**", month)
        self.assertIn("Me:** hi Alice", month)
        self.assertIn("⭐", month)
        self.assertIn("[photo](../../../media/photos/2025/2025-11/", month)
        self.assertIn("maps.apple.com/?ll=40.70000,-73.90000", month)
        group = [p for p in os.listdir(os.path.join(self.archive, "conversations", "groups"))][0]
        g = self.read(os.path.join("conversations", "groups", group, "2025-11.md"))
        self.assertIn("Bobby", g)            # name from the protobuf push name, not the base64 junk
        self.assertNotIn("CgAQ", g)
        self.assertIn("INDEX.md", os.listdir(self.archive))
        self.assertTrue(os.path.isfile(os.path.join(self.archive, "messages.db")))
        # second pass: nothing new, nothing rewritten
        res2 = self.ingest(d)
        self.assertEqual(res2["new"], 0)
        self.assertEqual(ws.render(self.con, self.archive)["files_written"], 0)
        # FTS works on the published copy
        pub = sqlite3.connect(os.path.join(self.archive, "messages.db"))
        hits = pub.execute("SELECT t.text FROM messages_fts f JOIN timeline t ON t.id=f.rowid "
                           "WHERE messages_fts MATCH 'hello'").fetchall()
        self.assertEqual(len(hits), 2)

    def test_iphone_plain_backup(self):
        d = self.fixture()
        bk = os.path.join(self.tmp, "Backup", "00008110-TESTUDID")
        os.makedirs(bk)
        man = sqlite3.connect(os.path.join(bk, "Manifest.db"))
        man.execute("CREATE TABLE Files (fileID TEXT PRIMARY KEY, domain TEXT, relativePath TEXT, flags INT, file BLOB)")
        for rel, src in (("ChatStorage.sqlite", os.path.join(d, "ChatStorage.sqlite")),
                         ("LID.sqlite", os.path.join(d, "LID.sqlite")),
                         ("Message/Media/111@lid/a/b/pic.jpg",
                          os.path.join(d, "Message", "Media", "111@lid", "a", "b", "pic.jpg"))):
            fid = hashlib.sha1((ws.WA_DOMAIN + "-" + rel).encode()).hexdigest()
            os.makedirs(os.path.join(bk, fid[:2]), exist_ok=True)
            shutil.copyfile(src, os.path.join(bk, fid[:2], fid))
            man.execute("INSERT INTO Files VALUES (?,?,?,1,NULL)", (fid, ws.WA_DOMAIN, rel))
        man.commit()
        man.close()
        import plistlib
        with open(os.path.join(bk, "Manifest.plist"), "wb") as f:
            plistlib.dump({"IsEncrypted": False}, f)
        with open(os.path.join(bk, "Info.plist"), "wb") as f:
            plistlib.dump({"Device Name": "Test iPhone", "Last Backup Date": "2026-11-25"}, f)
        self.assertEqual(len(ws.list_backups(os.path.dirname(bk))), 1)
        res = ws.extract_iphone(self.con, self.archive, os.path.dirname(bk))  # folder of backups → newest
        self.assertEqual(res["new"], 6)
        self.assertEqual(res["media_copied"], 1)
        src = self.con.execute("SELECT DISTINCT source FROM messages").fetchall()
        self.assertEqual([r[0] for r in src], ["iphone:00008110"])

    def test_two_macs_merge(self):
        d = self.fixture()
        self.ingest(d)
        # another Mac's drop with one extra message
        other = os.path.join(self.tmp, "other.db")
        oc = ws.open_master(other)
        names = ws.Names()
        extra = (7, 1, None, None, T0 - APPLE + 999, 0, '111@lid', None, 0, 'from the other mac', 'AAA9', None, 0, 0)
        d2 = os.path.join(self.tmp, "wa2")
        os.makedirs(d2)
        make_chatstorage(os.path.join(d2, "ChatStorage.sqlite"), [extra])
        ws.ingest_chatstorage(oc, os.path.join(d2, "ChatStorage.sqlite"), names, "mac:other", self.archive,
                              lambda r: None)
        oc.close()
        os.makedirs(os.path.join(self.archive, "_sync", "drops"))
        shutil.copyfile(other, os.path.join(self.archive, "_sync", "drops", "OtherMac.db"))
        merged = ws.merge_drops(self.con, self.archive)
        self.assertEqual(merged, [("OtherMac", 1)])
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 7)


class TestDriveCopy(Base):
    def test_compact_copy(self):
        d = TestPlanAB.fixture(self)
        TestPlanAB.ingest(self, d)
        ws.render(self.con, self.archive)
        vid = os.path.join(self.archive, "media", "videos", "2025", "clip.mp4")
        os.makedirs(os.path.dirname(vid))
        with open(vid, "wb") as f:
            f.write(b"0" * 100)
        drop = os.path.join(self.archive, "_sync", "drops")
        os.makedirs(drop, exist_ok=True)
        open(os.path.join(drop, "x.db"), "w").close()
        out = os.path.join(self.tmp, "drive")
        st = ws.build_drive_copy(self.archive, out)
        self.assertGreater(st["text"], 3)
        self.assertEqual(st["photos"], 1)
        self.assertTrue(os.path.isfile(os.path.join(out, "messages.db")))
        self.assertTrue(os.path.isfile(os.path.join(out, "INDEX.md")))
        self.assertTrue(os.path.isfile(os.path.join(out, "DRIVE_README.md")))
        self.assertFalse(os.path.exists(os.path.join(out, "media", "videos")))   # videos left out
        self.assertFalse(os.path.exists(os.path.join(out, "_sync", "drops")))    # drops stay local
        again = ws.build_drive_copy(self.archive, out)                          # nothing changed: nothing redone
        self.assertEqual(again["text"] + again["photos"] + again["media"], 0)


class TestPlanC(Base):
    def test_web_jsonl(self):
        wd = os.path.join(self.tmp, "web")
        os.makedirs(os.path.join(wd, "media"))
        with open(os.path.join(wd, "media", "W2.jpg"), "wb") as f:
            f.write(b"\xff\xd8web")
        lines = [
            {"kind": "contact", "id": "15550003333@s.whatsapp.net", "name": "Carol Web", "notify": "caz"},
            {"kind": "lidmap", "lid": "333@lid", "phone": "15550003333"},
            {"kind": "chat", "id": "333@lid", "name": None},
            {"kind": "message", "id": "W1", "chat": "333@lid", "fromMe": False, "ts": T0, "type": "conversation",
             "text": "web hello", "pushName": "caz"},
            {"kind": "message", "id": "W2", "chat": "333@lid", "fromMe": True, "ts": T0 + 5, "type": "imageMessage",
             "text": "look"},
            {"kind": "message", "id": "W3", "chat": "status@broadcast", "fromMe": False, "ts": T0, "type": "conversation",
             "text": "status update"},
            {"kind": "media", "id": "W2", "chat": "333@lid", "file": "media/W2.jpg"},
        ]
        with open(os.path.join(wd, "history-x.jsonl"), "w") as f:
            for o in lines:
                f.write(json.dumps(o) + "\n")
        res = ws.import_web(self.con, self.archive, wd)
        self.assertEqual(res["new"], 2)
        self.assertEqual(res["media_copied"], 1)
        ws.render(self.con, self.archive)
        txt = self.read("conversations/people/Carol Web/2025-11.md")
        self.assertIn("web hello", txt)
        self.assertIn("[photo]", txt)


class TestPlanD(Base):
    IOS = ("[24/11/2025, 14:01:02] Dan Export: Hi there\n"
           "[24/11/2025, 14:02:10] Me Myself: Second line\ncontinued here\n"
           "‎[24/11/2025, 14:03:00] Dan Export: ‎<attached: 00000003-PHOTO-2025-11-24-14-03-00.jpg>\n"
           "[25/11/2025, 09:00:00] Dan Export: 13th check\n")
    US = ("11/24/25, 2:01 PM - Eve Android: Morning\n"
          "11/24/25, 2:05 PM - Messages and calls are end-to-end encrypted.\n"
          "11/30/25, 10:15 AM - Eve Android: later\n")

    def test_ios_zip(self):
        z = os.path.join(self.tmp, "WhatsApp Chat - Dan Export.zip")
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("_chat.txt", self.IOS)
            zf.writestr("00000003-PHOTO-2025-11-24-14-03-00.jpg", b"\xff\xd8x")
        res = ws.import_export(self.con, self.archive, z, ["Me Myself"])
        self.assertEqual(res["chat"], "Dan Export")
        self.assertEqual(res["new"], 4)
        self.assertEqual(res["media_copied"], 1)
        ws.render(self.con, self.archive)
        txt = self.read("conversations/people/Dan Export/2025-11.md")
        self.assertIn("Me:** Second line\n  continued here", txt)
        self.assertIn("## 2025-11-25", txt)
        self.assertIn("[photo]", txt)
        # re-import is a no-op
        self.assertEqual(ws.import_export(self.con, self.archive, z, ["Me Myself"])["new"], 0)

    def test_us_android_txt(self):
        p = os.path.join(self.tmp, "WhatsApp Chat with Eve Android.txt")
        with open(p, "w", encoding="utf-8") as f:
            f.write(self.US)
        msgs = ws.parse_export_text(self.US)
        self.assertEqual(msgs[0]["when"].hour, 14)
        self.assertEqual(msgs[2]["when"].month, 11)
        self.assertEqual(msgs[2]["when"].day, 30)
        res = ws.import_export(self.con, self.archive, p, [])
        self.assertEqual(res["chat"], "Eve Android")
        self.assertEqual(res["messages"], 3)


if __name__ == "__main__":
    unittest.main()
