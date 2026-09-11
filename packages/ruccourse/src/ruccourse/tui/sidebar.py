"""The sidebar: what is wanted, and what has been won."""

from __future__ import annotations

from datetime import datetime

from rich.console import Group, RenderableType
from rich.text import Text
from textual.widgets import Static

from .. import theme
from ..courses import load_courses, load_selected
from ..paths import CoursePaths


class Sidebar(Static):
    DEFAULT_CSS = """
    Sidebar {
        width: 30; height: 1fr; padding: 0 1;
        border-left: solid ansi_bright_black;
    }
    """

    def __init__(self, paths: CoursePaths) -> None:
        super().__init__()
        self.paths = paths

    def on_mount(self) -> None:
        self.refresh_lists()
        # The files change under a run -- a win leaves the list -- and under
        # a capture in a browser; two reads a second is nothing.
        self.set_interval(0.5, self.refresh_lists)

    def refresh_lists(self) -> None:
        self.update(self.render_lists())

    def render_lists(self) -> RenderableType:
        wanted = load_courses(self.paths)
        won = load_selected(self.paths)
        lines: list[RenderableType] = [Text("Wanted", style=theme.STYLE_TITLE)]
        if wanted:
            lines.extend(
                Text.assemble((f"{course.row:>2} ", theme.STYLE_DIM), course.name)
                for course in wanted
            )
        else:
            lines.append(Text("   nothing yet — collect", style=theme.STYLE_DIM))
        lines.append(Text(""))
        lines.append(Text("Selected", style=theme.STYLE_TITLE))
        if won:
            for entry in won:
                when = _when(entry["when"])
                lines.append(
                    Text.assemble(
                        (f" {theme.OK} ", theme.STYLE_OK),
                        entry["name"],
                        (f"  {when}", theme.STYLE_DIM) if when else "",
                    )
                )
        else:
            lines.append(Text("   none yet", style=theme.STYLE_DIM))
        return Group(*lines)


def _when(stamp: str) -> str:
    try:
        return datetime.fromisoformat(stamp).strftime("%m-%d %H:%M")
    except ValueError:
        return ""
