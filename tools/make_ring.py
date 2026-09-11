"""Write ring.wav: the opening of Bach's C major Prelude, as bells.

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
    (1.0, 1.0, 1.6),
    (2.0, 0.5, 1.0),
    (2.98, 0.28, 0.7),
    (4.2, 0.14, 0.45),
    (5.4, 0.08, 0.3),
]
# The opening of Bach's Prelude in C major, BWV 846: four bars of the
# arpeggio figure, each half-bar a run of five notes then three, then the
# tonic to close. Public domain; the phrase everyone knows.
_PITCH = {
    "C4": 261.63,
    "D4": 293.66,
    "E4": 329.63,
    "G4": 392.0,
    "A4": 440.0,
    "B3": 246.94,
    "C5": 523.25,
    "D5": 587.33,
    "E5": 659.25,
    "F5": 698.46,
}
_BARS = [
    ("C4 E4 G4 C5 E5", "G4 C5 E5"),
    ("C4 D4 A4 D5 F5", "A4 D5 F5"),
    ("B3 D4 G4 D5 F5", "G4 D5 F5"),
    ("C4 E4 G4 C5 E5", "G4 C5 E5"),
]
SIXTEENTH = 0.165
"""Seconds per sixteenth: an unhurried tempo, about 90 to the quarter."""


def _phrase() -> list[tuple[float, float]]:
    """(hertz, offset in s) for the whole phrase."""
    notes: list[tuple[float, float]] = []
    at = 0.0
    for first, second in _BARS:
        for half in (first, second, first, second):
            for name in half.split():
                notes.append((_PITCH[name], at))
                at += SIXTEENTH
    notes.append((_PITCH["C4"], at))
    notes.append((_PITCH["C5"], at))
    return notes


NOTES = _phrase()
MOTIF_SECONDS = NOTES[-1][1] + 3.0
"""The phrase, and room for the last bell to fade."""
REPEATS = 1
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
