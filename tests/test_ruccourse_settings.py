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


def test_set_setting_reads_each_value_as_its_type(tmp_path: Path) -> None:
    from ruccourse.settings import set_setting

    paths = CoursePaths.create(tmp_path)
    assert set_setting(paths, "silent", "off") is False
    assert set_setting(paths, "silent", "Yes") is True
    assert set_setting(paths, "round_interval_minutes", "10") == 10
    assert set_setting(paths, "requests_per_second", "3") == 3.0
    assert str(load_settings(paths).reopens_at) == "06:00:00"
    set_setting(paths, "reopens_at", "06:30")
    assert str(load_settings(paths).reopens_at) == "06:30:00"
    assert set_setting(paths, "notify_url", "https://api.day.app/k/{text}") == (
        "https://api.day.app/k/{text}"
    )
    # "off" is the word for none, because a config key cannot hold nothing.
    assert set_setting(paths, "notify_url", "off") == ""
    assert set_setting(paths, "notify_email", "me@qq.com") == "me@qq.com"
    assert set_setting(paths, "notify_email", "off") == ""


@pytest.mark.parametrize(
    ("key", "value", "reason"),
    [
        # A bool that read anything unfamiliar as false stored `silent =
        # false` for a typed "maybe" without a word, and the chime woke someone.
        ("silent", "maybe", "true or false"),
        ("round_interval_minutes", "abc", "whole number"),
        ("requests_per_second", "fast", "a number"),
        ("round_interval_minutes", "7", "divide 60"),
        ("requests_per_second", "99999", "hard limit"),
        ("notify_url", "api.day.app/key", "URL, or off"),
        ("notify_email", "me-at-qq", "email address"),
        ("gap", "3", "Unknown config key"),
    ],
)
def test_set_setting_refuses_a_bad_value_naming_the_key(
    tmp_path: Path, key: str, value: str, reason: str
) -> None:
    from ruccourse.settings import set_setting

    paths = CoursePaths.create(tmp_path)
    with pytest.raises(ValueError, match=reason) as caught:
        set_setting(paths, key, value)
    assert key in str(caught.value)
    # Nothing was written: the value the run reads is the one from before.
    assert load_settings(paths) == load_settings(CoursePaths.create(tmp_path))
