"""Write draft scripts from video transcripts with a free AI model (GitHub Models).

    python -m shorts.generate --count 3

Input:  content/transcripts/<clip file name>.txt   (the transcript copied from YouTube)
Output: content/drafts/<id>.json                    (never rendered from here)

A draft becomes a video only when a person moves it to content/queue. That move is the
approval step. The model only sees the dialogue, so every draft must be read and checked.

Environment:
    GITHUB_TOKEN  token with "models: read" permission (provided by GitHub Actions)
    SOURCE_URL    link used as the source of the facts (the channel or the full video)
    MODELS        optional, comma-separated model ids to try in order
"""
from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import random
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from . import script

ROOT = Path(__file__).resolve().parent.parent
TRANSCRIPTS = ROOT / "content" / "transcripts"
DRAFTS = ROOT / "content" / "drafts"
QUEUE = ROOT / "content" / "queue"
DONE = ROOT / "content" / "done"

ENDPOINT = "https://models.github.ai/inference/chat/completions"
DEFAULT_MODELS = "openai/gpt-4.1-mini,openai/gpt-4o-mini,openai/gpt-4.1-nano"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_GEMINI_MODELS = "gemini-flash-latest,gemini-2.5-flash,gemini-flash-lite-latest,gemini-2.5-flash-lite"
CHUNK_CHARS = 12000          # keeps each request inside the free tier's input limit
WORDS_PER_SECOND = 2.7

# Longer unit names come first so "sekunder" is not read as "sekund" + "er".
_UNIT = r"(?:sekunder|sekund|minutter|minut|timer|time|seconds|second|minutes|minute|hours|hour)"
# Parts of a spoken duration are separated by a comma, "og"/"and" or a space. Requiring a
# separator keeps a caption like "2 minutes. Where are you?" from being swallowed when it
# is glued directly after "10 sekunder".
_SPOKEN = rf"\d+\s+{_UNIT}(?:(?:\s*,\s*|\s+og\s+|\s+and\s+|\s+)\d+\s+{_UNIT})*"
SPOKEN_RE = re.compile(rf"^{_SPOKEN}$")
# A time stamp at the start of a line, optionally glued to the spoken duration and the text,
# which is how YouTube's transcript often pastes: "0.130 sekunderOkay."
STAMP_RE = re.compile(rf"^(\d{{1,2}}[.:]\d{{2}}(?:[.:]\d{{2}})?)\s*(?:{_SPOKEN})?\s*(.*)$")

SYSTEM_PROMPT = """You write scripts for YouTube Shorts for a no-commentary GTA 6 walkthrough channel.
You get part of a video transcript: automatic captions of the game's dialogue. Each block starts with [seconds from the start of the video]. The captions contain mistakes, and censored words appear as [ __ ].

Propose Shorts that would make a viewer stop scrolling. Use only what the transcript supports. Never invent plot facts, names or events. If this part of the transcript has nothing strong, return fewer Shorts or none.

Two formats:
1. story: 6 to 10 narrated lines that retell one moment. Every line has "text" (8 to 18 words) and "start" (the second in the video where matching footage begins).
2. scene: one short narrated hook, then one line {"scene": seconds, "start": second} that plays 15 to 35 seconds of the original scene with game sound, then one narrated closing line. Use this for funny or dramatic dialogue.

Rules:
- The first line is the hook: at most 12 words, no greeting.
- The last line is a short question to the viewer.
- Narration is plain spoken English with no profanity, hashtags or emojis.
- The whole Short lasts 20 to 50 seconds. Narration runs at about 2.7 words per second.
- Titles: at most 60 characters, include "GTA 6", no spoilers of deaths or endings.
- Do not present rumours or guesses as facts.

Answer with JSON only, in this shape:
{"shorts": [{"slug": "kebab-case-name", "title": "...", "description": "one sentence", "tags": ["gta 6", "..."], "lines": [{"text": "...", "start": 123}, {"scene": 30, "start": 140}]}]}"""

DESCRIPTION_FOOTER = "\n\nFull GTA 6 walkthrough on the channel.\n\n#gta6 #gta6story #gta6gameplay"


# ---------- Transcript handling (pure) ----------

def to_seconds(stamp: str) -> int:
    total = 0
    for part in re.split(r"[.:]", stamp):
        total = total * 60 + int(part)
    return total


def parse_transcript(text: str) -> list[tuple[int, str]]:
    """Turn a transcript copied from YouTube into [(seconds, text)].

    Handles time stamps like 0.13, 12:41 or 1.02.03, either on their own line or glued to
    the text ("0.130 sekunderOkay."), and drops the spoken duplicates YouTube adds for
    screen readers ("0 sekunder", "1 minute, 2 seconds").
    """
    blocks: list[list] = []
    current = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        stamp = STAMP_RE.match(line)
        # Time only moves forward, so a caption that merely starts with a number like
        # "2.50 is all I have" is not mistaken for a time stamp.
        if stamp and (current is None or to_seconds(stamp.group(1)) >= current[0]):
            rest = stamp.group(2).strip()
            current = [to_seconds(stamp.group(1)), [rest] if rest else []]
            blocks.append(current)
        elif SPOKEN_RE.match(line) or current is None:
            continue
        else:
            current[1].append(line)
    return [(seconds, " ".join(parts)) for seconds, parts in blocks if parts]


def chunk_blocks(blocks, max_chars: int = CHUNK_CHARS) -> list[list]:
    chunks, current, size = [], [], 0
    for block in blocks:
        length = len(block[1]) + 8
        if current and size + length > max_chars:
            chunks.append(current)
            current, size = [], 0
        current.append(block)
        size += length
    if current:
        chunks.append(current)
    return chunks


def format_blocks(blocks) -> str:
    return "\n".join(f"[{seconds}] {text}" for seconds, text in blocks)


# ---------- Turning model output into scripts (pure) ----------

def extract_shorts(content: str) -> list:
    """Read the model's reply. Accepts plain JSON or JSON wrapped in a code fence."""
    start, end = content.find("{"), content.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("reply contains no JSON object")
    data = json.loads(content[start:end + 1])
    shorts = data.get("shorts") if isinstance(data, dict) else None
    if not isinstance(shorts, list):
        raise ValueError("reply has no 'shorts' list")
    return shorts


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def estimate_seconds(lines: list[dict]) -> float:
    words = sum(len(str(line.get("text", "")).split()) for line in lines)
    scenes = sum(float(line["scene"]) for line in lines if "scene" in line)
    return words / WORDS_PER_SECOND + scenes + 0.2 * len(lines)


def make_script(item: dict, number: int, clip: str, source_url: str, last_second: int, model: str) -> dict:
    """Build a script file from one model suggestion. Raises ValueError if it is unusable."""
    if not isinstance(item, dict):
        raise ValueError("suggestion is not an object")
    title = str(item.get("title", "")).strip()
    slug = re.sub(r"[^a-z0-9]+", "-", str(item.get("slug") or title).lower()).strip("-")[:40].strip("-")
    if not title or not slug:
        raise ValueError("missing title")

    lines = []
    for raw in item.get("lines") or []:
        if not isinstance(raw, dict):
            raise ValueError("a line is not an object")
        start = raw.get("start", 0)
        if not _is_number(start) or not 0 <= start <= last_second:
            raise ValueError(f"start {start!r} is outside the video")
        if "scene" in raw:
            if not _is_number(raw["scene"]):
                raise ValueError("scene length is not a number")
            lines.append({"scene": round(float(raw["scene"]), 1), "clip": clip, "start": start})
        else:
            text = str(raw.get("text", "")).strip()
            if "__" in text or "[" in text:
                raise ValueError("narration contains censored or bracketed text")
            lines.append({"text": text, "clip": clip, "start": start})

    seconds = estimate_seconds(lines)
    if not 15 <= seconds <= 57:
        raise ValueError(f"estimated length {seconds:.0f}s is outside 15-57s")

    tags = [str(t) for t in (item.get("tags") or []) if str(t).strip()][:8] or ["gta 6"]
    return {
        "id": f"{number:03d}-{slug}",
        "title": title,
        "description": str(item.get("description", "")).strip() + DESCRIPTION_FOOTER,
        "tags": tags,
        "status": "approved",
        "rumour": False,
        "sources": [source_url],
        "music": None,
        "generated_by": model,
        "lines": lines,
    }


def next_number(names) -> int:
    numbers = [int(m.group(1)) for m in (re.match(r"(\d+)-", str(n)) for n in names) if m]
    return max(numbers, default=0) + 1


def describe(s: dict, folder: str = "drafts") -> str:
    """Readable summary of a script for the run's summary page."""
    rows = [f"### {s['title']}", f"`content/{folder}/{s['id']}.json` – about {estimate_seconds(s['lines']):.0f}s", ""]
    for line in s["lines"]:
        stamp = f"{int(line['start']) // 60}:{int(line['start']) % 60:02d}"
        if "scene" in line:
            rows.append(f"- [{stamp}] SCENE with game sound, {line['scene']:g}s")
        else:
            rows.append(f"- [{stamp}] {line['text']}")
    return "\n".join(rows) + "\n"


# ---------- Model call (network) ----------

# Header sets to try, in order. The first is exactly what GitHub's own Actions example
# sends; the second adds the headers from the REST documentation.
HEADER_SETS = (
    ("minimal", []),
    ("rest", ["Accept: application/vnd.github+json", "X-GitHub-Api-Version: 2022-11-28"]),
)


def post_with_curl(payload: dict, token: str, extra_headers: list[str]) -> tuple[int, str, bytes]:
    """POST JSON with curl, the client GitHub documents for this endpoint.

    Returns (status code, content type, body). The token is passed in a temporary file,
    not on the command line.
    """
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "body.json").write_text(json.dumps(payload), encoding="utf-8")
        headers = [f"Authorization: Bearer {token}", "Content-Type: application/json"] + extra_headers
        (folder / "headers.txt").write_text("\n".join(headers) + "\n", encoding="utf-8")
        result = subprocess.run(
            ["curl", "-sS", "--max-time", "120", "-X", "POST", ENDPOINT,
             "-H", f"@{folder / 'headers.txt'}",
             "--data-binary", f"@{folder / 'body.json'}",
             "-o", str(folder / "reply.bin"),
             "-w", "%{http_code} %{content_type}"],
            capture_output=True, text=True,
        )
        if result.returncode != 0:
            raise RuntimeError(f"curl failed: {result.stderr.strip()[:300]}")
        code, _, content_type = result.stdout.strip().partition(" ")
        reply = folder / "reply.bin"
        return int(code or 0), content_type, reply.read_bytes() if reply.exists() else b""


def call_model(messages: list[dict], token: str, models: list[str]) -> tuple[str, str]:
    errors = []
    for model in models:
        payload = {
            "model": model,
            "messages": messages,
            "temperature": 0.8,
            "max_tokens": 3500,
            "response_format": {"type": "json_object"},
        }
        for name, extra in HEADER_SETS:
            try:
                code, content_type, raw = post_with_curl(payload, token, extra)
                info = f"status {code}, type {content_type}, headers {name}"
                if code >= 400:
                    raise ValueError(f"HTTP error ({info}); body starts: "
                                     f"{raw.decode('utf-8', 'replace')[:300]!r}")
                return read_reply(raw, info), model
            except (RuntimeError, ValueError, OSError) as exc:
                errors.append(f"{model}: {exc}")
    raise RuntimeError("no model answered. " + " | ".join(errors))


def gemini_text(data: dict) -> str:
    """Pull the answer text out of a Gemini API response."""
    try:
        parts = data["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError, TypeError):
        raise ValueError(f"reply has no text: {json.dumps(data)[:300]}") from None
    text = "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict))
    if not text.strip():
        raise ValueError(f"reply text is empty: {json.dumps(data)[:300]}")
    return text


def call_gemini(messages: list[dict], key: str, models: list[str]) -> tuple[str, str]:
    """Ask Google's Gemini API (free tier). The key is sent in a header, never in the URL."""
    payload = json.dumps({
        "systemInstruction": {"parts": [{"text": messages[0]["content"]}]},
        "contents": [{"role": "user", "parts": [{"text": messages[1]["content"]}]}],
        "generationConfig": {
            "temperature": 0.8,
            "maxOutputTokens": 8000,
            "responseMimeType": "application/json",
        },
    }).encode("utf-8")
    errors = []
    for model in models:
        request = urllib.request.Request(
            GEMINI_URL.format(model=model), data=payload, method="POST",
            headers={"x-goog-api-key": key, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                return gemini_text(json.load(response)), model
        except urllib.error.HTTPError as exc:
            errors.append(f"{model}: HTTP {exc.code} {exc.read().decode('utf-8', 'replace')[:300]}")
        except (ValueError, OSError) as exc:
            # OSError covers network errors and timeouts, so a slow answer moves on to the
            # next model instead of stopping the whole run.
            errors.append(f"{model}: {type(exc).__name__}: {exc}")
    raise RuntimeError("no Gemini model answered. " + " | ".join(errors))


def read_reply(raw: bytes, info: str = "") -> str:
    """Get the model's text out of a response body.

    Handles a plain JSON answer, a gzip-compressed one, and a streamed one ("data: ..."
    lines). Anything else raises ValueError with the start of the body, so the log shows
    what the server actually sent.
    """
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    text = raw.decode("utf-8", "replace").strip()

    if text.startswith("data:"):
        parts = []
        for line in text.splitlines():
            payload = line[len("data:"):].strip() if line.startswith("data:") else ""
            if not payload or payload == "[DONE]":
                continue
            try:
                choice = json.loads(payload)["choices"][0]
            except (ValueError, KeyError, IndexError, TypeError):
                continue
            piece = (choice.get("delta") or choice.get("message") or {}).get("content")
            if piece:
                parts.append(piece)
        if parts:
            return "".join(parts)
        raise ValueError(f"streamed reply had no text ({info}); body starts: {text[:300]!r}")

    try:
        data = json.loads(text)
    except ValueError:
        raise ValueError(f"reply is not JSON ({info}); body starts: {text[:300]!r}") from None
    try:
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise ValueError(f"reply has no message ({info}); body starts: {text[:300]!r}") from None


# ---------- Entry point ----------

def existing_scripts() -> tuple[list[str], list[str]]:
    names, titles = [], []
    for folder in (QUEUE, DONE, DRAFTS):
        for path in sorted(folder.glob("*.json")):
            names.append(path.name)
            try:
                titles.append(str(script.load(path).get("title", "")))
            except (ValueError, OSError):
                pass
    return names, [t for t in titles if t]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="shorts.generate")
    parser.add_argument("--count", type=int, default=3, help="how many drafts to write (1-10)")
    parser.add_argument("--auto-approve", action="store_true",
                        help="write straight to content/queue instead of content/drafts")
    parser.add_argument("--min-queue", type=int, default=0,
                        help="do nothing if the queue already holds this many scripts")
    args = parser.parse_args(argv)
    count = max(1, min(10, args.count))
    target = QUEUE if args.auto_approve else DRAFTS

    waiting = len(list(QUEUE.glob("*.json")))
    if args.min_queue > 0 and waiting >= args.min_queue:
        print(f"Queue already holds {waiting} script(s). Nothing to write.")
        return 0

    source_url = os.environ.get("SOURCE_URL", "").strip()
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if gemini_key:
        # Preferred: Google's Gemini API, free tier.
        token, ask = gemini_key, call_gemini
        model_list = os.environ.get("GEMINI_MODELS", "").strip() or DEFAULT_GEMINI_MODELS
    else:
        token, ask = os.environ.get("GITHUB_TOKEN", "").strip(), call_model
        model_list = os.environ.get("MODELS", "").strip() or DEFAULT_MODELS
    models = [m.strip() for m in model_list.split(",") if m.strip()]
    if not token:
        raise SystemExit("Neither GEMINI_API_KEY nor GITHUB_TOKEN is set.")
    if not source_url.startswith("http"):
        raise SystemExit("SOURCE_URL is not set (a link to the channel or the full video).")

    with open(ROOT / "config.json", encoding="utf-8") as f:
        cfg = json.load(f)

    jobs = []
    for path in sorted(TRANSCRIPTS.glob("*.txt")):
        blocks = parse_transcript(path.read_text(encoding="utf-8"))
        if not blocks:
            print(f"Skipping {path.name}: no time stamps found.")
            continue
        clip = path.name[:-len(".txt")]
        last_second = blocks[-1][0] + 60
        jobs += [(clip, last_second, chunk) for chunk in chunk_blocks(blocks)]
    if not jobs:
        raise SystemExit("No usable transcript in content/transcripts. Add <clip file name>.txt first.")
    random.shuffle(jobs)

    names, titles = existing_scripts()
    number = next_number(names)
    per_job = max(1, math.ceil(count / len(jobs)))
    written, rejected = [], []

    for clip, last_second, chunk in jobs:
        if len(written) >= count:
            break
        user = (
            f"Video file: {clip}\n"
            f"Propose up to {min(per_job, count - len(written))} Shorts from this part.\n"
            f"Topics already used, do not repeat them: {'; '.join(titles) or 'none'}\n\n"
            f"Transcript:\n{format_blocks(chunk)}"
        )
        try:
            content, model = ask(
                [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}],
                token, models,
            )
            suggestions = extract_shorts(content)
        except (RuntimeError, ValueError, OSError) as exc:
            rejected.append(f"request for {clip} failed: {exc}")
            continue

        for item in suggestions:
            if len(written) >= count:
                break
            try:
                draft = make_script(item, number, clip, source_url, last_second, model)
            except ValueError as exc:
                rejected.append(f"suggestion dropped: {exc}")
                continue
            problems = script.validate(draft, cfg)
            if problems:
                rejected.append(f"'{draft['title']}' dropped: {'; '.join(problems)}")
                continue
            target.mkdir(parents=True, exist_ok=True)
            (target / f"{draft['id']}.json").write_text(json.dumps(draft, indent=2) + "\n", encoding="utf-8")
            written.append(draft)
            titles.append(draft["title"])
            number += 1

    if args.auto_approve:
        note = ("Written straight to `content/queue`. They are rendered automatically. "
                "Watch each finished video before you upload it.")
    else:
        note = ("Read each one. To approve a draft, move its file from `content/drafts` to "
                "`content/queue`. Delete the ones you do not want.")
    summary = [f"## {len(written)} script(s) written", "", note, ""]
    summary += [describe(d, target.name) for d in written]
    if rejected:
        summary += ["## Dropped", ""] + [f"- {r}" for r in rejected]
    text = "\n".join(summary) + "\n"
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(text)
    return 0 if written else 1


if __name__ == "__main__":
    sys.exit(main())
