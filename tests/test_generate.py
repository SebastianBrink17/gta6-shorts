"""Tests for draft generation. No network access is used.

Run from the project root:  python -m unittest discover -s tests -v
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from shorts import generate, script  # noqa: E402

CFG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))

YOUTUBE_PASTE = """0.13
0 sekunder
Okay.
0.18
0 sekunder
What are you doing with my mother's car? Huh?
Hey, you're a psycho, you know.
10.44
10 sekunder
Hey. I just realized that I left my money in my car.
10.52
10 sekunder
2 minutes. Where are you? Got it.
1.02.03
1 time, 2 minutter og 3 sekunder
Late line.
"""


def story_item() -> dict:
    return {
        "slug": "Lucia Went Back!",
        "title": "Why Lucia Went Back (GTA 6)",
        "description": "Lucia got away and still ended up in prison.",
        "tags": ["gta 6", "lucia"],
        "lines": [
            {"text": "Lucia escaped the police in GTA 6. Then she went back.", "start": 735},
            {"text": "It starts in a coffee shop where the staff ask her to pay up.", "start": 363},
            {"text": "She says her money is in the car and promises two minutes.", "start": 644},
            {"text": "Instead she pulls out a gun and demands all of the cash.", "start": 667},
            {"text": "She runs across the rooftops and actually gets away from them.", "start": 745},
            {"text": "Would you have gone back for the same reason she did?", "start": 921},
        ],
    }


class TranscriptTests(unittest.TestCase):
    def test_to_seconds(self):
        self.assertEqual(generate.to_seconds("0.13"), 13)
        self.assertEqual(generate.to_seconds("12:41"), 761)
        self.assertEqual(generate.to_seconds("1.02.03"), 3723)

    def test_parse_youtube_paste(self):
        blocks = generate.parse_transcript(YOUTUBE_PASTE)
        self.assertEqual([b[0] for b in blocks], [13, 18, 644, 652, 3723])
        self.assertEqual(blocks[0][1], "Okay.")
        self.assertIn("psycho", blocks[1][1])
        # A real caption that starts like a duration must be kept.
        self.assertEqual(blocks[3][1], "2 minutes. Where are you? Got it.")
        self.assertEqual(blocks[4][1], "Late line.")

    def test_parse_glued_lines(self):
        # How the transcript looks when YouTube pastes time, spoken duration and text together.
        text = "\n".join([
            "0.130 sekunderOkay.",
            "0.170 sekunder[ __ ]",
            "1.011 sekundYou okay, miss? You know this guy?",
            "10.4410 sekunderHey. Hey. I just realized that I left my money in my car.",
            "10.5210 sekunder2 minutes. Where are you? Got it.",
            "59.0259 sekunderJason, it's me.",
        ])
        blocks = generate.parse_transcript(text)
        self.assertEqual([b[0] for b in blocks], [13, 17, 61, 644, 652, 3542])
        self.assertEqual(blocks[0][1], "Okay.")
        self.assertEqual(blocks[2][1], "You okay, miss? You know this guy?")
        self.assertEqual(blocks[3][1], "Hey. Hey. I just realized that I left my money in my car.")
        self.assertEqual(blocks[4][1], "2 minutes. Where are you? Got it.")
        self.assertEqual(blocks[5][1], "Jason, it's me.")

    def test_number_inside_a_block_is_not_a_time_stamp(self):
        blocks = generate.parse_transcript("10.00\nFirst line.\n2.50 is all I have.\n10.05\nNext.")
        self.assertEqual(blocks, [(600, "First line. 2.50 is all I have."), (605, "Next.")])

    def test_chunks_keep_every_block_in_order(self):
        blocks = [(i, "word " * 20) for i in range(50)]
        chunks = generate.chunk_blocks(blocks, max_chars=500)
        self.assertGreater(len(chunks), 1)
        self.assertEqual([b for chunk in chunks for b in chunk], blocks)

    def test_format(self):
        self.assertEqual(generate.format_blocks([(13, "Okay."), (18, "Hi")]), "[13] Okay.\n[18] Hi")


class DraftTests(unittest.TestCase):
    def test_story_becomes_valid_script(self):
        draft = generate.make_script(story_item(), 4, "part1.mp4", "https://example.com", 3600, "test-model")
        self.assertEqual(draft["id"], "004-lucia-went-back")
        self.assertTrue(all(line["clip"] == "part1.mp4" for line in draft["lines"]))
        self.assertEqual(script.validate(draft, CFG), [])

    def test_scene_becomes_valid_script(self):
        item = {
            "slug": "how-they-met", "title": "How Jason and Lucia Meet in GTA 6", "description": "x",
            "lines": [
                {"text": "This is how Jason and Lucia actually meet.", "start": 18},
                {"scene": 30, "start": 38},
                {"text": "Would you have played along?", "start": 152},
            ],
        }
        draft = generate.make_script(item, 5, "part1.mp4", "https://example.com", 3600, "test-model")
        self.assertEqual(draft["lines"][1], {"scene": 30.0, "clip": "part1.mp4", "start": 38})
        self.assertEqual(script.validate(draft, CFG), [])

    def test_start_outside_video_is_rejected(self):
        item = story_item()
        item["lines"][2]["start"] = 99999
        with self.assertRaises(ValueError):
            generate.make_script(item, 1, "part1.mp4", "https://example.com", 3600, "m")

    def test_censored_text_is_rejected(self):
        item = story_item()
        item["lines"][1]["text"] = "He says [ __ ] you and walks away from the whole thing."
        with self.assertRaises(ValueError):
            generate.make_script(item, 1, "part1.mp4", "https://example.com", 3600, "m")

    def test_too_long_is_rejected(self):
        item = story_item()
        item["lines"].insert(1, {"scene": 35, "start": 100})
        item["lines"].insert(1, {"scene": 35, "start": 200})
        with self.assertRaises(ValueError):
            generate.make_script(item, 1, "part1.mp4", "https://example.com", 3600, "m")

    def test_extract_shorts(self):
        fenced = '```json\n{"shorts": [{"title": "A"}]}\n```'
        self.assertEqual(generate.extract_shorts(fenced), [{"title": "A"}])
        with self.assertRaises(ValueError):
            generate.extract_shorts("Sorry, I cannot help.")
        with self.assertRaises(ValueError):
            generate.extract_shorts('{"other": 1}')

    def test_read_reply_plain_gzip_and_stream(self):
        import gzip
        plain = json.dumps({"choices": [{"message": {"content": "hello"}}]}).encode()
        self.assertEqual(generate.read_reply(plain), "hello")
        self.assertEqual(generate.read_reply(gzip.compress(plain)), "hello")
        stream = (
            'data: {"choices": [{"delta": {"content": "hel"}}]}\n\n'
            'data: {"choices": [{"delta": {"content": "lo"}}]}\n\n'
            "data: [DONE]\n"
        ).encode()
        self.assertEqual(generate.read_reply(stream), "hello")

    def test_read_reply_shows_what_the_server_sent(self):
        with self.assertRaises(ValueError) as caught:
            generate.read_reply(b"<!DOCTYPE html><html>Sign in</html>", "status 200")
        self.assertIn("Sign in", str(caught.exception))
        self.assertIn("status 200", str(caught.exception))
        with self.assertRaises(ValueError):
            generate.read_reply(b"")
        with self.assertRaises(ValueError):
            generate.read_reply(b'{"error": "nope"}')

    def test_gemini_text(self):
        data = {"candidates": [{"content": {"parts": [{"text": '{"shorts": '}, {"text": "[]}"}]}}]}
        self.assertEqual(generate.gemini_text(data), '{"shorts": []}')
        with self.assertRaises(ValueError):
            generate.gemini_text({"promptFeedback": {"blockReason": "SAFETY"}})
        with self.assertRaises(ValueError):
            generate.gemini_text({"candidates": [{"content": {"parts": [{"text": " "}]}}]})

    def test_next_number(self):
        self.assertEqual(generate.next_number([]), 1)
        self.assertEqual(generate.next_number(["001-a.json", "003-b.json", "notes.json"]), 4)

    def test_describe_lists_every_line(self):
        draft = generate.make_script(story_item(), 4, "part1.mp4", "https://example.com", 3600, "m")
        text = generate.describe(draft)
        self.assertIn("[12:15] Lucia escaped", text)
        self.assertEqual(text.count("\n- "), 6)


if __name__ == "__main__":
    unittest.main()
