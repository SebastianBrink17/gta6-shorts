"""Narration. 'piper' is a free, offline, open-source voice. 'dummy' writes silence for testing."""
from __future__ import annotations

import subprocess
import wave

DUMMY_RATE = 22050
DUMMY_WORDS_PER_SECOND = 2.8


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


def concat_wavs(paths, out_path, gap: float):
    """Join WAV files with `gap` seconds of silence after each one.

    Returns (timings, total) where timings is a list of (speech_start, speech_end) in seconds.
    """
    if not paths:
        raise ValueError("no audio files to join")
    timings = []
    t = 0.0
    params = None
    with wave.open(str(out_path), "wb") as out:
        for p in paths:
            with wave.open(str(p), "rb") as w:
                key = (w.getnchannels(), w.getsampwidth(), w.getframerate())
                if params is None:
                    params = key
                    out.setnchannels(key[0])
                    out.setsampwidth(key[1])
                    out.setframerate(key[2])
                elif key != params:
                    raise ValueError(f"{p} has a different audio format: {key} vs {params}")
                n = w.getnframes()
                out.writeframes(w.readframes(n))
            channels, width, rate = params
            dur = n / rate
            timings.append((t, t + dur))
            gap_frames = int(round(gap * rate))
            out.writeframes(b"\x00" * (gap_frames * channels * width))
            t += dur + gap_frames / rate
    return timings, t
