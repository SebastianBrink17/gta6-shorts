"""Automatic quality check of a rendered video. Nothing is released if this reports problems."""
from __future__ import annotations

import json
import os
import re
import subprocess


def probe(path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout
    return json.loads(out)


def mean_volume_db(path):
    err = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True,
    ).stderr
    m = re.search(r"mean_volume:\s*(-?[\d.]+|-inf) dB", err)
    if not m:
        return None
    return float("-inf") if m.group(1) == "-inf" else float(m.group(1))


def check_video(path, cfg: dict, check_loudness: bool = True) -> tuple[list[str], dict]:
    """Return (problems, info)."""
    problems: list[str] = []
    lim = cfg["limits"]
    v = cfg["video"]

    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        return ["output file is missing or empty"], {}
    size_mb = os.path.getsize(path) / 1_000_000
    if size_mb > lim["max_file_mb"]:
        problems.append(f"file is {size_mb:.0f} MB, max is {lim['max_file_mb']} MB")

    data = probe(path)
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    duration = float(data.get("format", {}).get("duration", 0) or 0)
    info = {"duration": round(duration, 2), "size_mb": round(size_mb, 1)}

    if video is None:
        problems.append("no video stream")
    elif (video.get("width"), video.get("height")) != (v["width"], v["height"]):
        problems.append(f"resolution is {video.get('width')}x{video.get('height')}, "
                        f"expected {v['width']}x{v['height']}")
    if audio is None:
        problems.append("no audio stream")
    if not lim["min_seconds"] <= duration <= lim["max_seconds"]:
        problems.append(f"duration is {duration:.1f}s, expected {lim['min_seconds']}-{lim['max_seconds']}s")

    if check_loudness and audio is not None:
        vol = mean_volume_db(path)
        info["mean_volume_db"] = vol
        if vol is None:
            problems.append("could not measure audio volume")
        elif vol < -40:
            problems.append(f"audio is nearly silent (mean volume {vol} dB)")

    return problems, info
