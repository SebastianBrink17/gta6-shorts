"""Command line entry point.

    python -m shorts.pipeline validate
    python -m shorts.pipeline render [--id ID] [--tts piper|dummy] [--allow-draft]

`render` takes one script from content/queue, builds out/<id>.mp4, runs the quality check,
records it in docs/data/videos.json and moves the script to content/done.
It never uploads or publishes anything.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import qc, render, script, subtitles, tts

ROOT = Path(__file__).resolve().parent.parent
QUEUE = ROOT / "content" / "queue"
DONE = ROOT / "content" / "done"
OUT = ROOT / "out"
CLIPS = ROOT / "assets" / "clips"
MUSIC = ROOT / "assets" / "music"
DATA = ROOT / "docs" / "data" / "videos.json"


def load_config() -> dict:
    with open(ROOT / "config.json", encoding="utf-8") as f:
        return json.load(f)


def queue_files() -> list[Path]:
    return sorted(QUEUE.glob("*.json"))


def cmd_validate(args, cfg) -> int:
    files = queue_files()
    if not files:
        print("Queue is empty.")
        return 0
    failed = 0
    for path in files:
        try:
            problems = script.validate(script.load(path), cfg, allow_draft=True)
        except (ValueError, OSError) as exc:
            problems = [f"cannot read file: {exc}"]
        if problems:
            failed += 1
            print(f"FAIL {path.name}")
            for p in problems:
                print(f"  - {p}")
        else:
            print(f"OK   {path.name}")
    return 1 if failed else 0


def pick(script_id: str, allow_draft: bool):
    for path in queue_files():
        s = script.load(path)
        if script_id:
            if s.get("id") == script_id:
                return path, s
        elif s.get("status") == "approved" or allow_draft:
            return path, s
    return None, None


def cmd_clips(args, cfg) -> int:
    """Print the footage files the next script needs, one per line.

    The workflow uses this to download only those files instead of the whole library.
    """
    _, s = pick(args.id, args.allow_draft)
    if s is None:
        return 0
    names = []
    for line in s.get("lines", []):
        if isinstance(line, dict) and line.get("clip"):
            name = Path(str(line["clip"])).name
            if name not in names:
                names.append(name)
    for name in names:
        print(name)
    return 0


def fail(title: str, problems: list[str]) -> int:
    print(f"{title}:", file=sys.stderr)
    for p in problems:
        print(f"  - {p}", file=sys.stderr)
    return 1


def record(entry: dict) -> None:
    data = {"updated": None, "videos": [], "channel_history": []}
    if DATA.exists():
        data.update(json.loads(DATA.read_text(encoding="utf-8")))
    data["videos"] = [v for v in data["videos"] if v.get("id") != entry["id"]] + [entry]
    data["updated"] = entry["created"]
    DATA.parent.mkdir(parents=True, exist_ok=True)
    DATA.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def cmd_render(args, cfg) -> int:
    path, s = pick(args.id, args.allow_draft)
    if s is None:
        print("Nothing to render (no approved script in content/queue).")
        return 0

    problems = script.validate(s, cfg, allow_draft=args.allow_draft)
    if problems:
        return fail(f"Script {path.name} failed validation", problems)

    sid = s["id"]
    lines = s["lines"]
    engine = args.tts or cfg["tts"]["engine"]
    fps = cfg["video"]["fps"]
    lim = cfg["limits"]
    sub = cfg["subtitles"]

    # Resolve clips and music before doing any heavy work.
    clips = []
    for i, line in enumerate(lines):
        clip = None
        if line.get("clip"):
            clip = CLIPS / Path(str(line["clip"])).name
            if not clip.is_file():
                return fail("Missing footage", [f"line {i + 1}: assets/clips/{clip.name} not found"])
        clips.append(clip)
    music = None
    if s.get("music"):
        music = MUSIC / Path(str(s["music"]["file"])).name
        if not music.is_file():
            return fail("Missing music", [f"assets/music/{music.name} not found"])

    work = OUT / "work" / sid
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    print(f"[1/6] Narration ({engine})")
    items = []
    for i, line in enumerate(lines):
        if script.is_scene(line):
            items.append(float(line["scene"]))  # silence in the voice track, game sound plays
        else:
            wav = work / f"line_{i:03d}.wav"
            tts.synth(engine, str(line["text"]).strip(), wav, cfg)
            items.append(wav)
    timings, total = tts.build_track(items, work / "narration.wav", cfg["tts"]["gap_seconds"])
    if not lim["min_seconds"] <= total <= lim["max_seconds"]:
        return fail("Wrong length", [f"video would be {total:.1f}s, expected "
                                     f"{lim['min_seconds']}-{lim['max_seconds']}s"])

    print("[2/6] Subtitles")
    events = []
    for line, (start, end) in zip(lines, timings):
        if not script.is_scene(line):
            events += subtitles.chunk_timings(str(line["text"]), start, end,
                                              sub["max_words"], sub["max_chars"])
    (work / "subs.ass").write_text(subtitles.build_ass(events, cfg), encoding="utf-8")

    print("[3/6] Video segments")
    counts = render.frame_counts([t[0] for t in timings], total, fps)
    names = []
    for i, (line, clip, frames) in enumerate(zip(lines, clips, counts)):
        name = f"seg_{i:03d}.mp4"
        render.make_segment(work / name, frames, cfg, clip=clip,
                            start=float(line.get("start", 0)), focus=float(line.get("focus", 0.5)))
        names.append(name)

    print("[4/6] Game sound")
    game_volume = float(cfg["audio"].get("game_volume", 0.25))
    clip_has_audio: dict = {}
    parts = []
    for i, (line, clip, frames) in enumerate(zip(lines, clips, counts)):
        samples = int(round(frames * render.GAME_RATE / fps))
        wav = None
        if clip is not None:
            if clip not in clip_has_audio:
                clip_has_audio[clip] = render.has_audio(clip)
            if clip_has_audio[clip]:
                wav = work / f"game_{i:03d}.wav"
                volume = 1.0 if script.is_scene(line) else game_volume
                render.extract_audio(wav, frames / fps, clip, float(line.get("start", 0)), volume)
        parts.append((wav, samples))
    use_game = any(wav is not None for wav, _ in parts)
    if use_game:
        render.build_game_track(parts, work / "game.wav")

    print("[5/6] Final render")
    out_path = OUT / f"{sid}.mp4"
    render.render_final(work, names, total, out_path, cfg, music=music, game_audio=use_game)

    print("[6/6] Quality check")
    problems, info = qc.check_video(out_path, cfg, check_loudness=(engine != "dummy" or use_game))
    if problems:
        return fail("Quality check failed, nothing was released", problems)

    created = datetime.now(timezone.utc).isoformat(timespec="seconds")
    notes = [
        f"# {s['title']}", "", s["description"], "",
        f"Tags: {', '.join(s.get('tags', []))}",
        f"Duration: {info['duration']}s, size: {info['size_mb']} MB, voice: {engine}",
        f"Footage: {sum(c is not None for c in clips)} of {len(clips)} lines use a clip, "
        f"game sound: {'yes' if use_game else 'no'}",
        "", "Sources:", *[f"- {src}" for src in s["sources"]], "",
        "Quality check passed. NOT published. Review the video before uploading.",
    ]
    (OUT / f"{sid}.md").write_text("\n".join(notes) + "\n", encoding="utf-8")

    record({
        "id": sid, "title": s["title"], "created": created, "status": "rendered",
        "duration": info["duration"], "voice": engine,
        "youtube_id": None, "views": 0, "likes": 0, "comments": 0,
    })
    DONE.mkdir(parents=True, exist_ok=True)
    shutil.move(str(path), str(DONE / path.name))

    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"id={sid}\n")
    print(f"Done: {out_path} ({info['duration']}s)")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="shorts.pipeline")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("validate", help="check every script in content/queue")
    r = sub.add_parser("render", help="render one script from content/queue")
    r.add_argument("--id", default="", help="script id (default: next approved script)")
    r.add_argument("--tts", default="", choices=["", "piper", "dummy"], help="voice engine")
    r.add_argument("--allow-draft", action="store_true", help="render even if not approved (testing)")
    c = sub.add_parser("clips", help="list the footage files the next script needs")
    c.add_argument("--id", default="", help="script id (default: next approved script)")
    c.add_argument("--allow-draft", action="store_true")
    args = parser.parse_args(argv)
    cfg = load_config()
    commands = {"validate": cmd_validate, "render": cmd_render, "clips": cmd_clips}
    return commands[args.command](args, cfg)


if __name__ == "__main__":
    sys.exit(main())
