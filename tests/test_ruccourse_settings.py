from pathlib import Path

import pytest
from ruccourse.paths import CoursePaths
from ruccourse.settings import load_settings, migrate_settings


def test_load_settings_defaults(tmp_path: Path) -> None:
    paths = CoursePaths.create(tmp_path)
    settings = load_settings(paths)
    assert settings.requests_per_second == 2.0
    assert settings.round_interval_minutes == 5


def test_migrate_settings_writes_toml(tmp_path: Path) -> None:
    paths = CoursePaths.create(tmp_path)
    assert migrate_settings(paths) is True
    assert paths.config_file.exists()
    assert migrate_settings(paths) is False


def test_an_unknown_key_is_an_error_naming_the_file(tmp_path: Path) -> None:
    """A renamed key must not slide back to its default in silence."""
    paths = CoursePaths.create(tmp_path)
    paths.ensure()
    paths.config_file.write_text("[course]\ngap = 3\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unknown setting") as caught:
        load_settings(paths)
    message = str(caught.value)
    assert "gap" in message
    assert str(paths.config_file) in message
    assert "round_interval_minutes" in message
