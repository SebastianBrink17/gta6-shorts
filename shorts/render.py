"""FFmpeg rendering: one video segment per narration line, joined, subtitled and mixed."""
from __future__ import annotations

import subprocess
from pathlib import Path

FFMPEG = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]


def frame_counts(starts: list[float], total: float, fps: int) -> list[int]:
    """Frames per segment, snapped to the frame grid so video and audio never drift apart."""
    bounds = [int(round(t * fps)) for t in list(starts) + [total]]
    bounds[0] = 0
    return [bounds[i + 1] - bounds[i] for i in range(len(starts))]


def make_segment(out_path, frames: int, cfg: dict, clip=None, start: float = 0.0, focus: float = 0.5) -> None:
    v = cfg["video"]
    w, h, fps = v["width"], v["height"], v["fps"]
    encode = ["-frames:v", str(frames), "-an", "-c:v", "libx264", "-preset", "veryfast",
              "-crf", "18", "-pix_fmt", "yuv420p", str(out_path)]
    if clip is None:
        cmd = FFMPEG + ["-f", "lavfi", "-i", f"color=c={v['background']}:s={w}x{h}:r={fps}"] + encode
    else:
        # Fill the vertical frame, crop horizontally around `focus` (0 = left, 1 = right),
        # and freeze the last frame if the clip is shorter than the narration line.
        vf = (
            f"scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h}:(iw-{w})*{focus}:(ih-{h})/2,"
            f"fps={fps},setsar=1,tpad=stop_mode=clone:stop_duration=120"
        )
        cmd = FFMPEG + ["-ss", str(start), "-i", str(clip), "-vf", vf] + encode
    subprocess.run(cmd, check=True)


def render_final(work: Path, segments: list[str], total: float, out_path: Path, cfg: dict,
                 music=None) -> None:
    """Expects narration.wav and subs.ass inside `work`. Segment names are relative to `work`."""
    (work / "list.txt").write_text("".join(f"file '{name}'\n" for name in segments), encoding="utf-8")
    subprocess.run(
        FFMPEG + ["-f", "concat", "-safe", "0", "-i", "list.txt", "-c", "copy", "joined.mp4"],
        check=True, cwd=work,
    )

    inputs = ["-i", "joined.mp4", "-i", "narration.wav"]
    graph = "[0:v]ass=subs.ass[v];[1:a]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[voice]"
    audio_out = "[voice]"
    if music is not None:
        inputs += ["-stream_loop", "-1", "-i", str(Path(music).resolve())]
        vol = cfg["audio"]["music_volume"]
        graph += (
            f";[2:a]aresample=48000,volume={vol}[bed]"
            ";[voice][bed]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[mix]"
        )
        audio_out = "[mix]"

    subprocess.run(
        FFMPEG + inputs + [
            "-filter_complex", graph, "-map", "[v]", "-map", audio_out,
            "-t", f"{total:.3f}",
            "-c:v", "libx264", "-preset", "medium", "-crf", str(cfg["video"]["crf"]),
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            "-movflags", "+faststart",
            str(Path(out_path).resolve()),
        ],
        check=True, cwd=work,
    )
