from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

LINUX_PLAYERS = [
    ["paplay"],
    ["aplay", "-q"],
    ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet"],
]


def _command_for(path: Path) -> list[str] | None:
    """Return the command that plays ``path``, or ``None`` if there is none."""
    if sys.platform == "darwin":
        return ["afplay", str(path)] if shutil.which("afplay") else None
    for candidate in LINUX_PLAYERS:
        if shutil.which(candidate[0]):
            return [*candidate, str(path)]
    return None


class Player:
    """Play the success chime using whatever the platform already provides.

    Deliberately dependency-free: the previous ``simpleaudio`` backend is an
    unmaintained C extension that ships no wheels for current Python versions.
    """

    def __init__(self, path: Path, *, silent: bool = True) -> None:
        self.path = path
        self.silent = silent or not path.exists()
        self._process: subprocess.Popen[bytes] | None = None
        self._command = None if self.silent else _command_for(path)
        if not self.silent and sys.platform != "win32" and self._command is None:
            self.silent = True

    def play(self) -> None:
        if self.silent:
            return
        if sys.platform == "win32":
            import winsound

            winsound.PlaySound(
                str(self.path),
                winsound.SND_FILENAME | winsound.SND_ASYNC,
            )
            return
        if self._command is None:
            return
        self.stop()
        self._process = subprocess.Popen(
            self._command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def stop(self) -> None:
        if sys.platform == "win32":
            if not self.silent:
                import winsound

                winsound.PlaySound(None, winsound.SND_PURGE)
            return
        if self._process is not None and self._process.poll() is None:
            self._process.terminate()
        self._process = None
