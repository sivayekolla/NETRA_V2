#!/usr/bin/env python3
"""Mux the rendered picture and the mixed soundtrack into the final film.

Re-encodes the silent render to H.264 (the OpenCV mp4v output plays, but
H.264 is what every player, browser and projector actually wants) and
attaches the AAC audio.

    python tools/assemble_film.py

Requires ffmpeg. Uses the binary bundled with imageio-ffmpeg if there is
none on PATH.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VIDEO = os.path.join(ROOT, "_video", "silent.mp4")
AUDIO = os.path.join(ROOT, "_audio", "master.wav")
OUT = os.path.join(ROOT, "NETRA_cinematic.mp4")


def find_ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        print("error: no ffmpeg found. pip install imageio-ffmpeg",
              file=sys.stderr)
        raise SystemExit(1)


def main() -> int:
    for path, what in ((VIDEO, "silent render"), (AUDIO, "soundtrack")):
        if not os.path.exists(path):
            print(f"error: missing {what}: {path}", file=sys.stderr)
            return 1

    ffmpeg = find_ffmpeg()
    print(f"ffmpeg: {ffmpeg}")

    cmd = [
        ffmpeg, "-y",
        "-i", VIDEO,
        "-i", AUDIO,
        # H.264 high profile, CRF 18 is visually lossless for this material.
        "-c:v", "libx264",
        "-preset", "slow",
        "-crf", "18",
        "-pix_fmt", "yuv420p",
        "-profile:v", "high",
        "-level", "4.1",
        # Put the index at the front so it streams / scrubs immediately.
        "-movflags", "+faststart",
        "-c:a", "aac",
        "-b:a", "256k",
        "-ar", "48000",
        # Stop at whichever track ends first — they are both 84 s, but this
        # guards against a truncated render leaving trailing black.
        "-shortest",
        OUT,
    ]

    print("encoding...")
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(result.stderr[-3000:], file=sys.stderr)
        return result.returncode

    mb = os.path.getsize(OUT) / (1024 * 1024)
    print(f"\nWrote {OUT}")
    print(f"  {mb:.1f} MB")

    # Report what actually landed in the container.
    probe = subprocess.run(
        [ffmpeg, "-i", OUT], capture_output=True, text=True
    ).stderr
    for line in probe.splitlines():
        if "Duration" in line or "Stream #" in line:
            print("  " + line.strip())

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
