"""Load and validate short scripts (JSON files in content/queue).

A line is either spoken:   {"text": "...", "clip": "file.mp4", "start": 12.5}
or a scene with game sound: {"scene": 8, "clip": "file.mp4", "start": 12.5}
"""
from __future__ import annotations

import json
import re

# Words that signal unconfirmed information.
HEDGES = ("rumor", "rumour", "unconfirmed", "reportedly", "leak", "speculation", "not confirmed")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,60}$")
MAX_SCENE_SECONDS = 40


def load(path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def is_scene(line) -> bool:
    return isinstance(line, dict) and "scene" in line


def full_text(script: dict) -> str:
    return " ".join(
        str(line.get("text", "")) for line in script.get("lines", []) if isinstance(line, dict)
    ).strip()


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate(script: dict, cfg: dict, allow_draft: bool = False) -> list[str]:
    """Return a list of problems. An empty list means the script may be rendered."""
    problems: list[str] = []
    lim = cfg["limits"]

    if not ID_RE.match(str(script.get("id", ""))):
        problems.append("id must be lowercase letters, digits and dashes (3-61 characters)")

    title = str(script.get("title", ""))
    if not title or len(title) > 100:
        problems.append("title is required and must be at most 100 characters")
    if not str(script.get("description", "")).strip():
        problems.append("description is required")

    if script.get("status") != "approved" and not allow_draft:
        problems.append("status is not 'approved' (a human must approve every script)")

    lines = script.get("lines")
    if not isinstance(lines, list):
        problems.append("lines must be a list")
        return problems
    has_scene = any(is_scene(line) for line in lines)
    min_lines = 2 if has_scene else lim["min_lines"]
    if not min_lines <= len(lines) <= lim["max_lines"]:
        problems.append(f"lines must be a list of {min_lines}-{lim['max_lines']} items")
        return problems

    for i, line in enumerate(lines):
        if not isinstance(line, dict):
            problems.append(f"line {i + 1}: must be an object")
            continue
        if is_scene(line):
            if not _number(line["scene"]) or not 1 <= line["scene"] <= MAX_SCENE_SECONDS:
                problems.append(f"line {i + 1}: scene must be 1-{MAX_SCENE_SECONDS} seconds")
            if not line.get("clip"):
                problems.append(f"line {i + 1}: a scene needs a clip")
        elif not str(line.get("text", "")).strip():
            problems.append(f"line {i + 1}: needs either text or scene")
        focus = line.get("focus", 0.5)
        if not _number(focus) or not 0 <= focus <= 1:
            problems.append(f"line {i + 1}: focus must be a number between 0 and 1")
        start = line.get("start", 0)
        if not _number(start) or start < 0:
            problems.append(f"line {i + 1}: start must be 0 or more seconds")
    if problems:
        return problems

    text = full_text(script)
    words = len(text.split())
    min_words = 0 if has_scene else lim["min_words"]
    if not min_words <= words <= lim["max_words"]:
        problems.append(f"script has {words} words, expected {min_words}-{lim['max_words']}")

    if not is_scene(lines[0]):
        hook_words = len(str(lines[0]["text"]).split())
        if hook_words > lim["max_hook_words"]:
            problems.append(f"hook (first line) has {hook_words} words, max is {lim['max_hook_words']}")

    sources = script.get("sources")
    if (
        not isinstance(sources, list)
        or not sources
        or not all(isinstance(s, str) and s.startswith(("http://", "https://")) for s in sources)
    ):
        problems.append("sources must list at least one URL that backs up the facts")

    has_hedge = any(h in text.lower() for h in HEDGES)
    is_rumour = bool(script.get("rumour", False))
    if has_hedge and not is_rumour:
        problems.append("text mentions a rumour/leak but 'rumour' is not set to true")
    if is_rumour and not has_hedge:
        problems.append("'rumour' is true, so the narration must clearly say it is unconfirmed")

    music = script.get("music")
    if music is not None:
        if not isinstance(music, dict) or not music.get("file") or not music.get("license"):
            problems.append("music needs both 'file' and 'license' (proof of permission)")

    return problems
