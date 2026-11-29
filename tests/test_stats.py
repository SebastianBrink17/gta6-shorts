"""Tests for the statistics logic. No network access is used.

Run from the project root:  python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from shorts import stats  # noqa: E402


class StatsTests(unittest.TestCase):
    def test_norm_ignores_case_and_punctuation(self):
        self.assertEqual(stats.norm("Why Lucia Went Back (GTA 6)"), stats.norm("why lucia went back - gta 6!"))
        self.assertNotEqual(stats.norm("Part 1"), stats.norm("Part 2"))

    def test_match_marks_video_as_published(self):
        videos = [
            {"id": "002", "title": "Why Lucia Went Back (GTA 6)", "status": "rendered", "youtube_id": None},
            {"id": "003", "title": "Not uploaded yet", "status": "rendered", "youtube_id": None},
        ]
        uploads = [
            {"id": "NEW", "title": "Why Lucia Went Back (GTA 6)", "published": "2026-11-30T10:00:00Z"},
            {"id": "LONG", "title": "GTA VI Walkthrough Part 1", "published": "2026-11-20T10:00:00Z"},
            {"id": "OLD", "title": "Why Lucia Went Back (GTA 6)", "published": "2026-11-01T10:00:00Z"},
        ]
        self.assertEqual(stats.match_uploads(videos, uploads), 1)
        self.assertEqual(videos[0]["youtube_id"], "NEW")  # newest upload wins
        self.assertEqual(videos[0]["status"], "published")
        self.assertIsNone(videos[1]["youtube_id"])
        self.assertEqual(stats.match_uploads(videos, uploads), 0)  # already matched

    def test_apply_stats_keeps_one_history_entry_per_day(self):
        videos = [{"id": "002", "youtube_id": "NEW"}, {"id": "003", "youtube_id": None}]
        stats.apply_stats(videos, {"NEW": {"views": 10, "likes": 1, "comments": 0}}, "2026-11-30")
        stats.apply_stats(videos, {"NEW": {"views": 15, "likes": 2, "comments": 0}}, "2026-11-30")
        stats.apply_stats(videos, {"NEW": {"views": 40, "likes": 3, "comments": 1}}, "2026-12-01")
        self.assertEqual(videos[0]["views"], 40)
        self.assertEqual(videos[0]["history"], [
            {"date": "2026-11-30", "views": 15},
            {"date": "2026-12-01", "views": 40},
        ])
        self.assertNotIn("views", videos[1])

    def test_channel_history_replaces_same_day(self):
        channel = {"subscribers": 5, "views": 100, "videos": 118}
        history = stats.add_channel_day([], channel, "2026-11-30")
        history = stats.add_channel_day(history, {**channel, "subscribers": 6}, "2026-11-30")
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["subscribers"], 6)

    def test_report(self):
        data = {
            "videos": [
                {"id": "002", "title": "Lucia", "youtube_id": "NEW", "views": 40, "likes": 3, "comments": 1,
                 "history": [{"date": "2026-11-30", "views": 15}, {"date": "2026-12-01", "views": 40}]},
                {"id": "003", "title": "Waiting", "youtube_id": None},
            ],
            "channel_history": [
                {"date": "2026-11-30", "subscribers": 5, "views": 100, "videos": 118},
                {"date": "2026-12-01", "subscribers": 7, "views": 160, "videos": 118},
            ],
        }
        report = stats.build_report(data, "2026-12-01")
        text = "\n".join(report["lines"])
        self.assertEqual(report["date"], "2026-12-01")
        self.assertIn("7 subscribers", text)
        self.assertIn("+2 subscribers", text)
        self.assertIn("+60 views", text)
        self.assertIn("2 created, 1 published", text)
        self.assertIn("Lucia: 40 views", text)
        self.assertIn("+25 since last report", text)
        self.assertIn("Waiting", text)

    def test_report_with_no_data(self):
        report = stats.build_report({"videos": [], "channel_history": []}, "2026-12-01")
        self.assertEqual(report["lines"], ["Shorts: 0 created, 0 published"])


if __name__ == "__main__":
    unittest.main()
