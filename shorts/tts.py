"""Narration. 'piper' is a free, offline, open-source voice. 'dummy' writes silence for testing."""
from __future__ import annotations

import subprocess
import wave

DUMMY_RATE = 22050
DUMMY_WORDS_PER_SECOND = 2.8
DEFAULT_PARAMS = (1, 2, DUMMY_RATE)  # channels, bytes per sample, sample rate


def synth_piper(text: str, out_path, cfg: dict) -> None:
    tts = cfg["tts"]
    subprocess.run(
        [
            "piper",
            "--model", str(tts["model"]),
            "--output_file", str(out_path),
            "--length_scale", str(tts.get("length_scale", 1.0)),
        ],
        input=text.encode("utf-8"),
        stdout=subprocess.DEVNULL,
        check=True,
    )


def synth_dummy(text: str, out_path, cfg: dict) -> None:
    seconds = max(0.6, len(text.split()) / DUMMY_WORDS_PER_SECOND)
    frames = int(seconds * DUMMY_RATE)
    with wave.open(str(out_path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(DUMMY_RATE)
        w.writeframes(b"\x00\x00" * frames)


ENGINES = {"piper": synth_piper, "dummy": synth_dummy}


def synth(engine: str, text: str, out_path, cfg: dict) -> None:
    if engine not in ENGINES:
        raise ValueError(f"unknown tts engine '{engine}', expected one of {sorted(ENGINES)}")
    ENGINES[engine](text, out_path, cfg)


def _is_silence(item) -> bool:
    return isinstance(item, (int, float))


def _params(path):
    with wave.open(str(path), "rb") as w:
        return (w.getnchannels(), w.getsampwidth(), w.getframerate())


def build_track(items, out_path, gap: float):
    """Build the narration track.

    Each item is either a WAV path (a spoken line, followed by `gap` seconds of silence)
    or a number (that many seconds of silence, used for scenes that play with game sound).

    Returns (timings, total): timings is a list of (start, end) in seconds, one per item.
    """
    if not items:
        raise ValueError("no audio items to join")
    wavs = [i for i in items if not _is_silence(i)]
    params = _params(wavs[0]) if wavs else DEFAULT_PARAMS
    channels, width, rate = params
    frame_bytes = channels * width

    timings = []
    pos = 0  # position in audio frames
    with wave.open(str(out_path), "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(width)
        out.setframerate(rate)
        for item in items:
            if _is_silence(item):
                n = int(round(float(item) * rate))
                out.writeframes(b"\x00" * (n * frame_bytes))
                pad = 0
            else:
                with wave.open(str(item), "rb") as w:
                    key = (w.getnchannels(), w.getsampwidth(), w.getframerate())
                    if key != params:
                        raise ValueError(f"{item} has a different audio format: {key} vs {params}")
                    n = w.getnframes()
                    out.writeframes(w.readframes(n))
                pad = int(round(gap * rate))
                out.writeframes(b"\x00" * (pad * frame_bytes))
            timings.append((pos / rate, (pos + n) / rate))
            pos += n + pad
    return timings, pos / rate


def concat_wavs(paths, out_path, gap: float):
    """Join spoken lines with `gap` seconds of silence after each one."""
    return build_track(list(paths), out_path, gap)
