from pathlib import Path

import pytest

from rucourse.paths import CoursePaths
from rucourse.settings import load_settings


def test_load_settings_defaults(tmp_path: Path) -> None:
    paths = CoursePaths.create(tmp_path)
    settings = load_settings(paths)
    assert settings.requests_per_second == 6.0
    assert settings.round_interval_minutes == 5


def test_an_unknown_key_is_an_error_naming_the_file(tmp_path: Path) -> None:
    """A renamed key must not slide back to its default in silence."""
    paths = CoursePaths.create(tmp_path)
    paths.ensure()
    paths.config_file.write_text("[course]\ngap = 3\n", encoding="utf-8")
    with pytest.raises(ValueError, match="不认识的设置") as caught:
        load_settings(paths)
    message = str(caught.value)
    assert "gap" in message
    assert str(paths.config_file) in message
    assert "round_interval_minutes" in message


def test_set_setting_reads_each_value_as_its_type(tmp_path: Path) -> None:
    from rucourse.settings import set_setting

    paths = CoursePaths.create(tmp_path)
    assert set_setting(paths, "round_interval_minutes", "10") == 10
    assert set_setting(paths, "requests_per_second", "3") == 3.0
    # "off" is the word for none, because a config key cannot hold nothing.
    assert set_setting(paths, "notify_email", "me@qq.com") == "me@qq.com"
    assert set_setting(paths, "notify_email", "off") == ""


@pytest.mark.parametrize(
    ("key", "value", "reason"),
    [
        ("round_interval_minutes", "abc", "整数"),
        ("requests_per_second", "fast", "数字"),
        ("round_interval_minutes", "7", "整除 60"),
        ("requests_per_second", "99999", "上限"),
        ("notify_email", "me-at-qq", "邮箱地址"),
        ("gap", "3", "没有这项设置"),
    ],
)
def test_set_setting_refuses_a_bad_value_naming_the_key(
    tmp_path: Path, key: str, value: str, reason: str
) -> None:
    from rucourse.settings import set_setting

    paths = CoursePaths.create(tmp_path)
    with pytest.raises(ValueError, match=reason) as caught:
        set_setting(paths, key, value)
    assert key in str(caught.value)
    # Nothing was written: the run still reads the defaults.
    assert not paths.config_file.exists()
    assert load_settings(paths) == load_settings(CoursePaths.create(tmp_path / "x"))


def test_only_what_differs_from_the_defaults_is_saved(tmp_path: Path) -> None:
    """A default written down outlives a change to it, and a removed setting
    left in the file is an error."""
    from rucourse.settings import set_setting

    paths = CoursePaths.create(tmp_path)
    set_setting(paths, "smtp_port", "587")
    assert paths.config_file.read_text(encoding="utf-8").split() == [
        "[course]",
        "smtp_port",
        "=",
        "587",
    ]
    # Set back to the default, it leaves the file again.
    set_setting(paths, "smtp_port", "465")
    assert "smtp_port" not in paths.config_file.read_text(encoding="utf-8")
