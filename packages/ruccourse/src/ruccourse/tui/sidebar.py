"""The sidebar: what is wanted, and what has been won."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from rich.console import Group, RenderableType
from rich.text import Text
from textual.widgets import Static

from .. import theme
from ..courses import load_courses, load_selected
from ..paths import CoursePaths
from ..view import RunView


class Sidebar(Static):
    DEFAULT_CSS = """
    Sidebar {
        width: 30%; min-width: 30; max-width: 48; height: 1fr; padding: 1 2;
        border-left: solid ansi_bright_black;
    }
    """

    def __init__(self, paths: CoursePaths) -> None:
        super().__init__()
        self.paths = paths
        self.live_wins: tuple[str, ...] = ()
        """Won in the run on screen. A real win is in selected.json too; a
        rehearsal's is only here, and says so."""
        self.rehearsal = False
        self._seen: tuple[float, float] | None = None
        """The two files' modification times as last drawn. The app is left
        running all night; parsing two JSON files twice a second for a list
        that changes a few times a week is work for nothing."""

    def watch_run(self, view: RunView) -> None:
        if (view.wins, view.rehearsal) != (self.live_wins, self.rehearsal):
            self.live_wins, self.rehearsal = view.wins, view.rehearsal
            self.refresh_lists()

    def on_mount(self) -> None:
        self.refresh_lists()
        # The files change under a run -- a win leaves the list -- and under
        # a capture in a browser; two reads a second is nothing.
        self.set_interval(0.5, self._poll)

    def refresh_lists(self, *, force: bool = True) -> None:
        stamps = (_mtime(self.paths.courses_file), _mtime(self.paths.selected_file))
        if force or stamps != self._seen:
            self._seen = stamps
            self.update(self.render_lists())

    def _poll(self) -> None:
        self.refresh_lists(force=False)

    def render_lists(self) -> RenderableType:
        """One list: a circle before a course still wanted, a tick before
        one whose seat is won."""
        try:
            wanted = load_courses(self.paths)
            broken = False
        except ValueError:
            # Read twice a second on a timer: a broken file is something
            # to say on screen, not an exception that closes the app.
            wanted, broken = [], True
        won = load_selected(self.paths)
        lines: list[RenderableType] = [Text("Courses", style=theme.ACCENT)]
        if broken:
            lines.append(
                Text(
                    "   courses.json is unreadable — collect", style=theme.STYLE_BLOCKED
                )
            )
        lines.extend(
            Text.assemble(
                (f" {theme.PENDING} ", theme.STYLE_NAME),
                (course.name, theme.STYLE_COURSE),
                (f"  {course.row}", theme.STYLE_DIM),
            )
            for course in wanted
        )
        for entry in won:
            when = _when(entry["when"])
            lines.append(
                Text.assemble(
                    (f" {theme.OK} ", theme.STYLE_OK),
                    (entry["name"], theme.STYLE_OK),
                    (f"  {when}", theme.STYLE_DIM),
                )
            )
        remembered = {entry["name"] for entry in won}
        lines.extend(
            Text.assemble(
                (f" {theme.OK} ", theme.STYLE_OK),
                (name, theme.STYLE_OK),
                ("  rehearsal" if self.rehearsal else "  just now", theme.STYLE_DIM),
            )
            for name in self.live_wins
            if name not in remembered
        )
        if not wanted and not won and not self.live_wins and not broken:
            lines.append(Text("   nothing yet — collect", style=theme.STYLE_DIM))
        return Group(*lines)


def _when(stamp: str) -> str:
    try:
        return datetime.fromisoformat(stamp).strftime("%m-%d %H:%M")
    except ValueError:
        return ""


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return -1.0
