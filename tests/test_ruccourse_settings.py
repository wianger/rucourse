from pathlib import Path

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
