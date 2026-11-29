"""Subtitles built from the script text itself, so they can never contain transcription errors.

Each narration line is split into short chunks. A chunk's share of the line's speaking time
is proportional to its length in characters.
"""
from __future__ import annotations

import re


def chunk_words(text: str, max_words: int = 3, max_chars: int = 16) -> list[str]:
    chunks: list[str] = []
    cur: list[str] = []
    for word in text.split():
        cand = cur + [word]
        if cur and (len(cand) > max_words or len(" ".join(cand)) > max_chars):
            chunks.append(" ".join(cur))
            cur = [word]
        else:
            cur = cand
    if cur:
        chunks.append(" ".join(cur))
    return chunks


def chunk_timings(text: str, start: float, end: float, max_words: int = 3, max_chars: int = 16):
    """Return [(start, end, chunk)] covering exactly start..end."""
    chunks = chunk_words(text, max_words, max_chars)
    if not chunks:
        return []
    weights = [len(c) + 1 for c in chunks]
    total = sum(weights)
    events = []
    acc = 0
    t0 = start
    for i, (chunk, weight) in enumerate(zip(chunks, weights)):
        acc += weight
        t1 = end if i == len(chunks) - 1 else start + (end - start) * acc / total
        events.append((t0, t1, chunk))
        t0 = t1
    return events


def ass_time(t: float) -> str:
    cs = int(round(max(0.0, t) * 100))
    return f"{cs // 360000}:{(cs // 6000) % 60:02d}:{(cs // 100) % 60:02d}.{cs % 100:02d}"


def clean(text: str, uppercase: bool) -> str:
    text = re.sub(r"[{}\\\r\n]", "", text).strip()
    return text.upper() if uppercase else text


def build_ass(events, cfg: dict) -> str:
    sub = cfg["subtitles"]
    video = cfg["video"]
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {video['width']}
PlayResY: {video['height']}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{sub['font']},{sub['size']},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,7,2,2,60,60,{sub['margin_bottom']},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    pop = r"{\fscx88\fscy88\t(0,80,\fscx100\fscy100)}"
    rows = [
        f"Dialogue: 0,{ass_time(s)},{ass_time(e)},Default,,0,0,0,,{pop}{clean(text, sub.get('uppercase', True))}"
        for s, e, text in events
    ]
    return header + "\n".join(rows) + "\n"
