import stat
import sys
from pathlib import Path

import pytest
from ruclogin import code2semester, semester2code
from ruclogin.auth import (
    has_required_cookies,
    parse_set_cookie_headers,
    write_cookie_cache,
)
from ruclogin.paths import LoginPaths, normalize_domain
from ruclogin.settings import LoginSettings, write_settings


def test_semester_conversion() -> None:
    assert semester2code("2023-2024学年春季学期") == "2023-2024-1"
    assert code2semester("2023-2024-2") == "2023-2024学年夏季学期"


def test_normalize_domain() -> None:
    assert normalize_domain("jw.ruc.edu.cn") == "jw"
    assert normalize_domain("v") == "v"


def test_browser_setting_normalizes_supported_channels() -> None:
    assert LoginSettings(browser="chromium").browser == "chromium"
    assert LoginSettings(browser="chrome").browser == "chrome"
    assert LoginSettings(browser="edge").browser == "msedge"


def test_required_cookies() -> None:
    assert has_required_cookies({"SESSION": "s", "token": "t"}, "jw")
    assert not has_required_cookies({"SESSION": "s"}, "jw")
    assert has_required_cookies({"access_token": "t"}, "v")


def test_parse_set_cookie_headers() -> None:
    cookies = parse_set_cookie_headers(
        [
            "SESSION=abc; Path=/; HttpOnly",
            "token=def; Path=/; Secure",
        ]
    )
    assert cookies == {"SESSION": "abc", "token": "def"}


# os.chmod on Windows only toggles the read-only bit, so the POSIX mode says
# nothing there. Access control on that platform is the ACL's job.
posix_only = pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX permission bits are meaningless on Windows"
)


@posix_only
def test_session_files_are_owner_only(tmp_path: Path) -> None:
    """A saved SESSION/token pair is as good as the account itself."""
    paths = LoginPaths.create(tmp_path)
    write_cookie_cache(paths, "jw", {"SESSION": "s", "token": "t"})
    mode = stat.S_IMODE(paths.cookie_cache_path("jw").stat().st_mode)
    assert mode & 0o077 == 0
    assert stat.S_IMODE(paths.state_dir.stat().st_mode) & 0o077 == 0


@posix_only
def test_written_config_is_owner_only(tmp_path: Path) -> None:
    paths = LoginPaths.create(tmp_path)
    write_settings(LoginSettings(username="u"), paths)
    assert stat.S_IMODE(paths.config_file.stat().st_mode) & 0o077 == 0
