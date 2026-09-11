"""The Courses screen: the one list `collect`, `courses move` and
`courses remove` all operate on, in one place."""

from __future__ import annotations

import asyncio
from typing import ClassVar, cast

from rich.console import RenderableType
from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, DataTable, RichLog, Static

from .. import theme
from ..collector import collect_courses_async
from ..course import Course, renumber
from ..courses import load_courses, save_courses
from ..paths import CoursePaths
from .dashboard import WidgetVoice


class CaptureIntoPane(WidgetVoice):
    """The capture's voice: each click lands in the log as it happens."""

    def captured(self, name: str, *, again: bool) -> None:
        if again:
            self.say(f"  already captured {name}")
        else:
            self.say(f"  [green]captured[/green] {name}")


class CoursesPane(Vertical):
    DEFAULT_CSS = """
    CoursesPane { padding: 0 1; }
    CoursesPane #toolbar { height: auto; margin: 1 0; }
    CoursesPane #toolbar Button { margin-right: 1; }
    CoursesPane #note { height: auto; color: $text-muted; }
    CoursesPane DataTable { height: auto; max-height: 50%; }
    CoursesPane #log { height: 1fr; border-top: solid $panel; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("u", "move(-1)", "Move up"),
        Binding("d", "move(1)", "Move down"),
        Binding("x", "remove", "Remove"),
    ]

    def __init__(self, paths: CoursePaths) -> None:
        super().__init__()
        self.paths = paths
        self.courses: list[Course] = []
        self._capture: asyncio.Task[None] | None = None

    def compose(self) -> ComposeResult:
        with Horizontal(id="toolbar"):
            yield Button("Capture in browser", id="capture", variant="primary")
            yield Button("Move up", id="up")
            yield Button("Move down", id="down")
            yield Button("Remove", id="remove", variant="error")
        yield Static(
            "Position 1 gets the largest share of requests. "
            "Capturing opens a browser: click each course you want once, "
            "then close the window.",
            id="note",
        )
        table: DataTable[str] = DataTable(cursor_type="row", zebra_stripes=True)
        table.add_columns("#", "Course", "Semester")
        yield table
        yield RichLog(id="log", wrap=True, markup=False)

    def on_mount(self) -> None:
        self.reload()

    def _line(self, text: RenderableType) -> None:
        self.query_one("#log", RichLog).write(text)

    def _table(self) -> DataTable[str]:
        return cast("DataTable[str]", self.query_one(DataTable))

    def reload(self) -> None:
        self.courses = load_courses(self.paths)
        table = self._table()
        cursor = table.cursor_row
        table.clear()
        for course in self.courses:
            table.add_row(
                str(course.row), course.name, course.semester_label, key=str(course.row)
            )
        if self.courses:
            table.move_cursor(row=min(cursor, len(self.courses) - 1))

    # -- reorder and remove -------------------------------------------------

    def _selected(self) -> int | None:
        if not self.courses:
            return None
        return self._table().cursor_row

    def action_move(self, by: int) -> None:
        index = self._selected()
        if index is None:
            return
        target = index + by
        if not 0 <= target < len(self.courses):
            return
        entries = list(self.courses)
        entries.insert(target, entries.pop(index))
        save_courses(self.paths, renumber(entries))
        self.reload()
        self._table().move_cursor(row=target)

    def action_remove(self) -> None:
        index = self._selected()
        if index is None:
            return
        dropped = self.courses[index]
        entries = [course for course in self.courses if course is not dropped]
        save_courses(self.paths, renumber(entries))
        self._line(Text(f"Removed {dropped.name}.", style=theme.STYLE_DIM))
        self.reload()

    @on(Button.Pressed, "#up")
    def _up(self) -> None:
        self.action_move(-1)

    @on(Button.Pressed, "#down")
    def _down(self) -> None:
        self.action_move(1)

    @on(Button.Pressed, "#remove")
    def _remove(self) -> None:
        self.action_remove()

    # -- capture ------------------------------------------------------------

    @on(Button.Pressed, "#capture")
    def _start_capture(self) -> None:
        if self._capture is None or self._capture.done():
            self._capture = asyncio.create_task(self._run_capture())

    async def _run_capture(self) -> None:
        button = self.query_one("#capture", Button)
        button.disabled = True
        try:
            await collect_courses_async(
                paths=self.paths, voice=CaptureIntoPane(self._line)
            )
        except Exception as exc:
            self._line(Text(str(exc), style=theme.STYLE_BLOCKED))
        finally:
            button.disabled = False
            self.reload()
