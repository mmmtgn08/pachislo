"""コア機能のテスト（YouTube は偽の API で検証）。  python -m unittest discover -s tests -v"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

TMP = tempfile.mkdtemp(prefix="nss-test-")
os.environ["NSS_DATA_DIR"] = TMP
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nss import config, db, factcheck, graphics, license, log, pipeline, youtube  # noqa: E402


class FactcheckTest(unittest.TestCase):
    def test_numbers_ja(self):
        self.assertIn(150000000.0, factcheck.numbers_ja("1億5000万キロ"))
        self.assertIn(384400.0, factcheck.numbers_ja("約38万4400キロ"))
        self.assertIn(15000000.0, factcheck.numbers_ja("1500万度"))
        self.assertIn(1300000.0, factcheck.numbers_ja("130万個"))

    def test_check_numbers(self):
        ev = ["it would take 1.3 million Earths to fill the Sun's volume"]
        self.assertEqual(factcheck.check_numbers("地球が約130万個入ります。", ev), [])
        self.assertEqual(factcheck.check_numbers("地球が約200万個入ります。", ev), [2000000.0])

    def test_normalize(self):
        self.assertIn(factcheck.normalize("nothing - not even light - can escape"),
                      factcheck.normalize("nothing – not even light – can escape"))


class LicenseTest(unittest.TestCase):
    def test_rules(self):
        ok = license.classify({"title": "Saturn", "description": "Saturn rings", "keywords": ["Saturn"],
                               "credit": "NASA/JPL-Caltech/Space Science Institute", "center": "JPL"})
        self.assertEqual(ok[0], "approved")
        self.assertEqual(license.classify({"title": "x", "description": "© 2020 someone", "center": "JPL"})[0], "rejected")
        self.assertEqual(license.classify({"title": "Expedition crew portrait", "description": "", "center": "JSC"})[0], "pending")
        self.assertEqual(license.classify({"title": "Jupiter", "description": "", "credit": "NASA/JPL-Caltech/SwRI/MSSS/Kevin Gill",
                                           "center": "JPL"})[0], "pending")
        self.assertEqual(license.classify({"title": "Hispan@s", "description": "Productor: X", "center": "GSFC"})[0], "rejected")


class WrapTest(unittest.TestCase):
    def test_wrap(self):
        lines = graphics.wrap_ja("木星の大赤斑は、地球よりも大きな巨大な嵐です。", 13)
        self.assertEqual(lines, ["木星の大赤斑は、", "地球よりも大きな巨大な嵐です。"])
        for l in graphics.wrap_ja("しかも木星は、わずか約10時間で1回転するほどの高速回転。", 13):
            self.assertLessEqual(len(l), 15)

    def test_mask(self):
        self.assertNotIn("SECRET", log.mask('{"refresh_token": "SECRET"}'))


class FakeInsert:
    def __init__(self, store, body):
        self.store, self.body = store, body

    def next_chunk(self):
        self.store["inserted"].append(self.body)
        import uuid; return None, {"id": "YT" + uuid.uuid4().hex[:8]}


class FakeYT:
    def __init__(self, store):
        self.store = store

    def videos(self):
        s = self.store

        class V:
            def insert(self, part, body, media_body):
                return FakeInsert(s, body)
        return V()


class UploadTest(unittest.TestCase):
    def setUp(self):
        db.init()
        self.store = {"inserted": [], "marker_found": None}
        self.vid = pipeline.new_video_id()
        f = Path(TMP) / f"{self.vid}.mp4"
        f.write_bytes(b"0" * 100)
        with db.connect() as con:
            con.execute("INSERT INTO videos(id, topic_id, status, title, description, tags, video_path, created_at, updated_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?)", (self.vid, "sun_size", "approved", "t", f"d\n管理ID: {self.vid}", "[]",
                                                        str(f), db.now_utc(), db.now_utc()))
        self.patches = [
            mock.patch.object(youtube, "service", lambda *a, **k: FakeYT(self.store)),
            mock.patch.object(youtube, "find_uploaded_by_marker", lambda m, **k: self.store["marker_found"]),
            mock.patch("googleapiclient.http.MediaFileUpload", lambda *a, **k: None),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def settings(self, public=False):
        s = config.load_settings()
        s["automation"]["public_enabled"] = public
        return s

    def test_private_when_public_disabled(self):
        slot = datetime.now(timezone.utc) + timedelta(hours=3)
        yid = youtube.upload(self.vid, slot, self.settings(False))
        body = self.store["inserted"][0]
        self.assertEqual(body["status"]["privacyStatus"], "private")
        self.assertNotIn("publishAt", body["status"])
        self.assertEqual(db.get_video(self.vid)["youtube_id"], yid)

    def test_scheduled_when_public_enabled(self):
        slot = datetime.now(timezone.utc) + timedelta(hours=3)
        youtube.upload(self.vid, slot, self.settings(True))
        st = self.store["inserted"][0]["status"]
        self.assertEqual(st["privacyStatus"], "private")
        self.assertIn("publishAt", st)

    def test_no_double_upload(self):
        youtube.upload(self.vid, None, self.settings())
        youtube.upload(self.vid, None, self.settings())
        self.assertEqual(len(self.store["inserted"]), 1)

    def test_resume_after_crash_detects_existing(self):
        db.update_video(self.vid, status="uploading")
        self.store["marker_found"] = "EXISTING1"
        yid = youtube.upload(self.vid, None, self.settings())
        self.assertEqual(yid, "EXISTING1")
        self.assertEqual(self.store["inserted"], [])

    def test_refuse_unapproved(self):
        db.update_video(self.vid, status="awaiting_approval")
        with self.assertRaises(RuntimeError):
            youtube.upload(self.vid, None, self.settings())

    def test_refuse_revoked_asset(self):
        with db.connect() as con:
            con.execute("INSERT INTO assets(id, source, media_type, license_status) VALUES ('a1','nasa_images','image','rejected')")
            con.execute("INSERT INTO video_assets VALUES (?, 'a1')", (self.vid,))
        with self.assertRaises(RuntimeError):
            youtube.upload(self.vid, None, self.settings())
        self.assertEqual(self.store["inserted"], [])


class SchedulerTest(unittest.TestCase):
    def test_slots(self):
        from nss import scheduler
        s = config.load_settings()
        slots = scheduler.upcoming_slots(s)
        self.assertTrue(all(sl.tzinfo is not None for sl in slots))
        self.assertTrue(all(sl.strftime("%H:%M") in s["automation"]["slots_jst"] for sl in slots))


if __name__ == "__main__":
    try:
        unittest.main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
