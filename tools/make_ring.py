"""Write ring.wav: a bell chime, a rising major arpeggio, heard three times.

Synthesised rather than downloaded, so it carries no licence but ours.
Run from the repo root: `uv run python tools/make_ring.py`.
"""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

RATE = 44100
OUT = Path("packages/ruccourse/src/ruccourse/ring.wav")

# A struck bell, not a sine: (ratio to the fundamental, amplitude, decay in s).
PARTIALS = [
    (1.0, 1.0, 2.4),
    (2.0, 0.55, 1.6),
    (2.98, 0.32, 1.1),
    (4.2, 0.18, 0.7),
    (5.4, 0.1, 0.45),
]
# C5 E5 G5 C6 rising, then G5 with C6 as a soft resolution: (hertz, offset in s).
NOTES = [
    (523.25, 0.00),
    (659.25, 0.28),
    (783.99, 0.56),
    (1046.5, 0.84),
    (783.99, 1.55),
    (1046.5, 1.55),
]
MOTIF_SECONDS = 4.2
REPEATS = 3
"""Someone asleep needs more than one."""
HEADROOM = 0.6
"""A chime, not a klaxon."""


def render() -> list[float]:
    samples = [0.0] * int(RATE * MOTIF_SECONDS * REPEATS)
    for repeat in range(REPEATS):
        for hertz, offset in NOTES:
            start = int((repeat * MOTIF_SECONDS + offset) * RATE)
            for ratio, amplitude, decay in PARTIALS:
                span = min(len(samples) - start, int(RATE * decay * 3))
                for k in range(span):
                    t = k / RATE
                    envelope = math.exp(-t / decay) * min(1.0, t / 0.004)
                    samples[start + k] += (
                        amplitude * envelope * math.sin(2 * math.pi * hertz * ratio * t)
                    )
    scale = HEADROOM / max(abs(v) for v in samples)
    return [v * scale for v in samples]


def main() -> None:
    samples = render()
    with wave.open(str(OUT), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(b"".join(struct.pack("<h", int(v * 32767)) for v in samples))
    print(f"{OUT}: {len(samples) / RATE:.1f}s")


if __name__ == "__main__":
    main()
