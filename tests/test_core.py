"""Tests for the parts that need no FFmpeg and no voice model.

Run from the project root:  python -m unittest discover -s tests -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from shorts import render, script, subtitles, tts  # noqa: E402

CFG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))


def good_script() -> dict:
    return {
        "id": "test-script",
        "title": "A test title",
        "description": "A test description",
        "status": "approved",
        "sources": ["https://www.rockstargames.com/VI"],
        "lines": [
            {"text": "This is the hook line of the video."},
            {"text": "Here is a second line with some more words in it to fill the time."},
            {"text": "A third line keeps the story going with a few extra details for viewers."},
            {"text": "The fourth line adds one more fact that is backed up by the source."},
            {"text": "And the last line asks the viewer a simple question."},
        ],
    }


class ScriptTests(unittest.TestCase):
    def test_good_script_passes(self):
        self.assertEqual(script.validate(good_script(), CFG), [])

    def test_draft_is_blocked(self):
        s = good_script()
        s["status"] = "draft"
        self.assertTrue(script.validate(s, CFG))
        self.assertEqual(script.validate(s, CFG, allow_draft=True), [])

    def test_sources_required(self):
        s = good_script()
        s["sources"] = []
        self.assertTrue(any("sources" in p for p in script.validate(s, CFG)))

    def test_rumour_must_be_flagged(self):
        s = good_script()
        s["lines"][1]["text"] = "A new leak says the second city is much bigger than anyone expected."
        self.assertTrue(any("rumour" in p for p in script.validate(s, CFG)))
        s["rumour"] = True
        self.assertEqual(script.validate(s, CFG), [])

    def test_rumour_flag_needs_spoken_warning(self):
        s = good_script()
        s["rumour"] = True
        self.assertTrue(any("unconfirmed" in p for p in script.validate(s, CFG)))

    def test_music_needs_license(self):
        s = good_script()
        s["music"] = {"file": "track.mp3"}
        self.assertTrue(any("music" in p for p in script.validate(s, CFG)))

    def test_long_hook_is_rejected(self):
        s = good_script()
        s["lines"][0]["text"] = " ".join(["word"] * 20)
        self.assertTrue(any("hook" in p for p in script.validate(s, CFG)))

    def test_scene_script_passes(self):
        s = good_script()
        s["lines"] = [
            {"text": "Watch how Jason and Lucia first met."},
            {"scene": 20, "clip": "part1.mp4", "start": 13},
            {"text": "Would you have trusted her?"},
        ]
        self.assertEqual(script.validate(s, CFG), [])

    def test_scene_needs_clip_and_sane_length(self):
        s = good_script()
        s["lines"] = [{"text": "A short hook."}, {"scene": 20}]
        self.assertTrue(any("clip" in p for p in script.validate(s, CFG)))
        s["lines"] = [{"text": "A short hook."}, {"scene": 500, "clip": "part1.mp4"}]
        self.assertTrue(any("scene must be" in p for p in script.validate(s, CFG)))

    def test_line_needs_text_or_scene(self):
        s = good_script()
        s["lines"][2] = {"clip": "part1.mp4"}
        self.assertTrue(any("text or scene" in p for p in script.validate(s, CFG)))

    def test_example_in_queue_is_valid(self):
        for path in (ROOT / "content" / "queue").glob("*.json"):
            self.assertEqual(script.validate(script.load(path), CFG, allow_draft=True), [], path.name)


class SubtitleTests(unittest.TestCase):
    TEXT = "Vice City is only a small part of the GTA 6 map."

    def test_chunks_keep_all_words_and_limits(self):
        chunks = subtitles.chunk_words(self.TEXT, 3, 16)
        self.assertEqual(" ".join(chunks).split(), self.TEXT.split())
        for c in chunks:
            self.assertLessEqual(len(c.split()), 3)

    def test_timings_cover_the_line_exactly(self):
        events = subtitles.chunk_timings(self.TEXT, 2.0, 5.0)
        self.assertEqual(events[0][0], 2.0)
        self.assertEqual(events[-1][1], 5.0)
        for (s0, e0, _), (s1, _, _) in zip(events, events[1:]):
            self.assertLess(s0, e0)
            self.assertEqual(e0, s1)

    def test_ass_time(self):
        self.assertEqual(subtitles.ass_time(0), "0:00:00.00")
        self.assertEqual(subtitles.ass_time(61.5), "0:01:01.50")
        self.assertEqual(subtitles.ass_time(3600), "1:00:00.00")

    def test_ass_file_has_one_row_per_event(self):
        ass = subtitles.build_ass([(0, 1, "hello {x}"), (1, 2, "world")], CFG)
        self.assertEqual(ass.count("Dialogue:"), 2)
        self.assertIn("HELLO X", ass)


class AudioTests(unittest.TestCase):
    def test_concat_and_frame_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            paths = []
            for i, text in enumerate(["one two three four", "five six seven eight nine ten"]):
                p = tmp / f"{i}.wav"
                tts.synth("dummy", text, p, CFG)
                paths.append(p)
            timings, total = tts.concat_wavs(paths, tmp / "all.wav", 0.2)

        self.assertEqual(len(timings), 2)
        self.assertEqual(timings[0][0], 0.0)
        self.assertAlmostEqual(timings[1][0], timings[0][1] + 0.2, places=3)
        self.assertAlmostEqual(total, timings[1][1] + 0.2, places=3)

        counts = render.frame_counts([t[0] for t in timings], total, 30)
        self.assertEqual(sum(counts), round(total * 30))
        self.assertTrue(all(c > 0 for c in counts))

    def test_track_with_scene_silence(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            a, b = tmp / "a.wav", tmp / "b.wav"
            tts.synth("dummy", "one two three four", a, CFG)
            tts.synth("dummy", "five six seven eight", b, CFG)
            timings, total = tts.build_track([a, 10, b], tmp / "all.wav", 0.2)

        self.assertEqual(len(timings), 3)
        self.assertAlmostEqual(timings[1][1] - timings[1][0], 10.0, places=3)
        self.assertAlmostEqual(timings[2][0], timings[1][1], places=3)
        self.assertAlmostEqual(total, timings[2][1] + 0.2, places=3)

    def test_track_of_only_scenes(self):
        with tempfile.TemporaryDirectory() as tmp:
            timings, total = tts.build_track([5, 7.5], Path(tmp) / "all.wav", 0.2)
        self.assertAlmostEqual(total, 12.5, places=3)

    def test_game_track_is_exact_length(self):
        import wave
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            src = tmp / "src.wav"
            with wave.open(str(src), "wb") as w:
                w.setnchannels(2)
                w.setsampwidth(2)
                w.setframerate(render.GAME_RATE)
                w.writeframes(b"\x01\x00\x01\x00" * 1000)
            out = tmp / "game.wav"
            render.build_game_track([(src, 1600), (None, 800), (src, 500)], out)
            with wave.open(str(out), "rb") as w:
                self.assertEqual(w.getnframes(), 2900)

    def test_unknown_engine(self):
        with self.assertRaises(ValueError):
            tts.synth("nope", "text", "x.wav", CFG)


if __name__ == "__main__":
    unittest.main()
