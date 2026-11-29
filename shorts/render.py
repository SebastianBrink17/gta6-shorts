"""FFmpeg rendering: one video segment per line, joined, subtitled and mixed with sound."""
from __future__ import annotations

import subprocess
import wave
from pathlib import Path

FFMPEG = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
GAME_RATE = 48000  # sample rate of the game-sound track (stereo, 16 bit)


def frame_counts(starts: list[float], total: float, fps: int) -> list[int]:
    """Frames per segment, snapped to the frame grid so video and audio never drift apart."""
    bounds = [int(round(t * fps)) for t in list(starts) + [total]]
    bounds[0] = 0
    return [bounds[i + 1] - bounds[i] for i in range(len(starts))]


def make_segment(out_path, frames: int, cfg: dict, clip=None, start: float = 0.0, focus: float = 0.5) -> None:
    """Video only. Sound is handled separately so it stays sample-exact."""
    v = cfg["video"]
    w, h, fps = v["width"], v["height"], v["fps"]
    encode = ["-frames:v", str(frames), "-an", "-c:v", "libx264", "-preset", "veryfast",
              "-crf", "18", "-pix_fmt", "yuv420p", str(out_path)]
    if clip is None:
        cmd = FFMPEG + ["-f", "lavfi", "-i", f"color=c={v['background']}:s={w}x{h}:r={fps}"] + encode
    else:
        # Fill the vertical frame, crop horizontally around `focus` (0 = left, 1 = right),
        # and freeze the last frame if the clip is shorter than the line.
        vf = (
            f"scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h}:(iw-{w})*{focus}:(ih-{h})/2,"
            f"fps={fps},setsar=1,tpad=stop_mode=clone:stop_duration=120"
        )
        cmd = FFMPEG + ["-ss", str(start), "-i", str(clip), "-vf", vf] + encode
    subprocess.run(cmd, check=True)


def has_audio(clip) -> bool:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
         "-of", "csv=p=0", str(clip)],
        check=True, capture_output=True, text=True,
    ).stdout
    return bool(out.strip())


def extract_audio(out_wav, seconds: float, clip, start: float, volume: float) -> None:
    """Cut the clip's own sound for one line, with tiny fades so cuts do not click."""
    fade_out = max(0.0, seconds - 0.06)
    af = (
        f"aresample={GAME_RATE},aformat=sample_fmts=s16:channel_layouts=stereo,"
        f"volume={volume},apad,afade=t=in:d=0.03,afade=t=out:st={fade_out:.3f}:d=0.06"
    )
    subprocess.run(
        FFMPEG + ["-ss", str(start), "-i", str(clip), "-vn", "-af", af,
                  "-t", f"{seconds:.6f}", "-c:a", "pcm_s16le", str(out_wav)],
        check=True,
    )


def build_game_track(parts, out_path) -> None:
    """Join per-line game sound into one track that is exactly as long as the video.

    parts: list of (wav_path_or_None, samples). None means silence for that line.
    """
    frame_bytes = 4  # stereo, 16 bit
    with wave.open(str(out_path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(GAME_RATE)
        for path, samples in parts:
            data = b""
            if path is not None:
                with wave.open(str(path), "rb") as w:
                    key = (w.getnchannels(), w.getsampwidth(), w.getframerate())
                    if key != (2, 2, GAME_RATE):
                        raise ValueError(f"{path} has an unexpected audio format: {key}")
                    data = w.readframes(samples)
            data = data[: samples * frame_bytes]
            out.writeframes(data + b"\x00" * (samples * frame_bytes - len(data)))


def render_final(work: Path, segments: list[str], total: float, out_path: Path, cfg: dict,
                 music=None, game_audio: bool = False) -> None:
    """Expects narration.wav, subs.ass (and game.wav if game_audio) inside `work`."""
    (work / "list.txt").write_text("".join(f"file '{name}'\n" for name in segments), encoding="utf-8")
    subprocess.run(
        FFMPEG + ["-f", "concat", "-safe", "0", "-i", "list.txt", "-c", "copy", "joined.mp4"],
        check=True, cwd=work,
    )

    inputs = ["-i", "joined.mp4", "-i", "narration.wav"]
    graph = (
        "[0:v]ass=subs.ass[v];"
        f"[1:a]loudnorm=I=-14:TP=-1.5:LRA=11,aresample={GAME_RATE},"
        "aformat=channel_layouts=stereo[voice]"
    )
    labels = ["[voice]"]
    index = 2
    if game_audio:
        inputs += ["-i", "game.wav"]
        graph += f";[{index}:a]aresample={GAME_RATE}[game]"
        labels.append("[game]")
        index += 1
    if music is not None:
        inputs += ["-stream_loop", "-1", "-i", str(Path(music).resolve())]
        vol = cfg["audio"]["music_volume"]
        graph += f";[{index}:a]aresample={GAME_RATE},volume={vol}[bed]"
        labels.append("[bed]")

    audio_out = "[voice]"
    if len(labels) > 1:
        graph += (
            ";" + "".join(labels)
            + f"amix=inputs={len(labels)}:duration=first:dropout_transition=0:normalize=0,"
            "alimiter=limit=0.95[mix]"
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
