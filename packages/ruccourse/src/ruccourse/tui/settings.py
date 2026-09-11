"""The Settings screen: every key of the config file as a field, saved with
the same validation `config set` applies."""

from __future__ import annotations

from datetime import time

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Button, Input, Label, Static, Switch

from .. import theme
from ..paths import CoursePaths
from ..settings import CourseSettings, load_settings, write_settings


class SettingsPane(VerticalScroll):
    DEFAULT_CSS = """
    SettingsPane { padding: 0 1; }
    SettingsPane .row { height: auto; }
    SettingsPane .row Label { width: 32; margin-top: 1; }
    SettingsPane .row Input { width: 24; }
    SettingsPane #toolbar { height: auto; margin: 1 0; }
    SettingsPane #toolbar Button { margin-right: 1; }
    SettingsPane #status { height: auto; }
    """

    def __init__(self, paths: CoursePaths) -> None:
        super().__init__()
        self.paths = paths
        self.status_text = Text("")

    def compose(self) -> ComposeResult:
        settings = load_settings(self.paths)
        with Horizontal(id="toolbar"):
            yield Button("Save", id="save", variant="primary")
            yield Button("Reload", id="reload")
        yield Static("", id="status")
        for key, value in settings.model_dump().items():
            with Horizontal(classes="row"):
                yield Label(key)
                if isinstance(value, bool):
                    yield Switch(value=value, id=f"field-{key}")
                else:
                    yield Input(value=_as_text(value), id=f"field-{key}")

    def _status(self, text: Text) -> None:
        self.status_text = text
        self.query_one("#status", Static).update(text)

    def values(self) -> dict[str, object]:
        data: dict[str, object] = {}
        for key, value in CourseSettings().model_dump().items():
            if isinstance(value, bool):
                data[key] = self.query_one(f"#field-{key}", Switch).value
            else:
                data[key] = self.query_one(f"#field-{key}", Input).value
        return data

    @on(Button.Pressed, "#save")
    def _save(self) -> None:
        try:
            settings = CourseSettings(**self.values())  # pyright: ignore[reportArgumentType]
        except ValueError as exc:
            self._status(Text(f"{theme.BLOCKED} {exc}", style=theme.STYLE_BLOCKED))
            return
        write_settings(settings, self.paths)
        self._status(
            Text(f"{theme.OK} Saved to {self.paths.config_file}", style=theme.STYLE_OK)
        )

    @on(Button.Pressed, "#reload")
    def _reload(self) -> None:
        settings = load_settings(self.paths)
        for key, value in settings.model_dump().items():
            if isinstance(value, bool):
                self.query_one(f"#field-{key}", Switch).value = value
            else:
                self.query_one(f"#field-{key}", Input).value = _as_text(value)
        self._status(Text("Reloaded.", style=theme.STYLE_DIM))


def _as_text(value: object) -> str:
    if isinstance(value, time):
        return value.strftime("%H:%M")
    return str(value)
