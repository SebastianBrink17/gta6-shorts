"""Tests for the upload and scheduling logic. No network access is used.

Run from the project root:  python -m unittest discover -s tests -v
"""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from shorts import stats, upload  # noqa: E402


class PublishTimeTests(unittest.TestCase):
    def test_winter_time(self):
        # 29 Nov 05:10 UTC is 06:10 in Denmark. Tomorrow 06:00 Danish time is 05:00 UTC.
        now = datetime(2026, 11, 29, 5, 10, tzinfo=timezone.utc)
        self.assertEqual(upload.publish_time(now), "2026-11-30T05:00:00Z")

    def test_summer_time(self):
        # 1 Jul 04:40 UTC is 06:40 in Denmark. Tomorrow 06:00 Danish time is 04:00 UTC.
        now = datetime(2026, 7, 1, 4, 40, tzinfo=timezone.utc)
        self.assertEqual(upload.publish_time(now), "2026-07-02T04:00:00Z")

    def test_late_evening_still_means_next_danish_day(self):
        # 29 Nov 23:30 UTC is already 30 Nov 00:30 in Denmark, so "tomorrow" is 1 Dec.
        now = datetime(2026, 11, 29, 23, 30, tzinfo=timezone.utc)
        self.assertEqual(upload.publish_time(now), "2026-12-01T05:00:00Z")


class MetadataTests(unittest.TestCase):
    def test_video_is_private_and_scheduled(self):
        s = {"title": "T" * 150, "description": "Desc", "tags": ["gta 6", "lucia"]}
        meta = upload.build_metadata(s, "2026-11-30T05:00:00Z")
        self.assertEqual(meta["status"]["privacyStatus"], "private")
        self.assertEqual(meta["status"]["publishAt"], "2026-11-30T05:00:00Z")
        self.assertFalse(meta["status"]["selfDeclaredMadeForKids"])
        self.assertEqual(len(meta["snippet"]["title"]), 100)
        self.assertEqual(meta["snippet"]["tags"], ["gta 6", "lucia"])

    def test_mark_uploaded(self):
        data = {"videos": [{"id": "004-x", "status": "rendered", "youtube_id": None}]}
        self.assertTrue(upload.mark_uploaded(data, "004-x", "YT1", "2026-11-30T05:00:00Z"))
        self.assertEqual(data["videos"][0]["status"], "scheduled")
        self.assertEqual(data["videos"][0]["youtube_id"], "YT1")
        self.assertFalse(upload.mark_uploaded(data, "unknown", "YT2", "2026-11-30T05:00:00Z"))


class ScheduledStatusTests(unittest.TestCase):
    def test_scheduled_becomes_published_when_public(self):
        videos = [{"id": "004-x", "youtube_id": "YT1", "status": "scheduled"}]
        stats.apply_stats(videos, {"YT1": {"views": 3, "likes": 0, "comments": 0}}, "2026-11-30")
        self.assertEqual(videos[0]["status"], "published")

    def test_deleted_video_is_marked_after_publish_time(self):
        videos = [{"id": "004-x", "youtube_id": "YT1", "status": "scheduled",
                   "publish_at": "2026-11-30T05:00:00Z"}]
        before = datetime(2026, 11, 30, 4, 0, tzinfo=timezone.utc)
        stats.mark_not_public(videos, {}, before)
        self.assertEqual(videos[0]["status"], "scheduled")
        after = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)
        stats.mark_not_public(videos, {}, after)
        self.assertEqual(videos[0]["status"], "not public")

    def test_report_separates_scheduled_from_published(self):
        data = {"videos": [
            {"id": "004-x", "title": "Waiting", "youtube_id": "YT1", "status": "scheduled",
             "publish_at": "2026-11-30T05:00:00Z"},
            {"id": "005-y", "title": "Live", "youtube_id": "YT2", "status": "published", "views": 9},
        ], "channel_history": []}
        text = "\n".join(stats.build_report(data, "2026-11-29")["lines"])
        self.assertIn("2 created, 1 published", text)
        self.assertIn("Scheduled: Waiting", text)
        self.assertIn("Live: 9 views", text)


if __name__ == "__main__":
    unittest.main()
