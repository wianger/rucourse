import stat
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from ruclogin import code2semester, gen_semester_codes, semester2code
from ruclogin.auth import (
    CookieCheck,
    SessionState,
    check_cookies_detailed,
    has_required_cookies,
    parse_set_cookie_headers,
    write_cookie_cache,
)
from ruclogin.paths import LoginPaths, normalize_domain
from ruclogin.settings import LoginSettings, write_settings


def test_semester_conversion() -> None:
    assert semester2code("2023-2024学年春季学期") == "2023-2024-1"
    assert code2semester("2023-2024-2") == "2023-2024学年夏季学期"


def test_semester_codes_reach_the_coming_academic_year() -> None:
    """Next year's courses are selected this summer, so its codes must be listed."""
    year = datetime.now().year
    codes = gen_semester_codes().split(",")
    assert f"{year}-{year + 1}-1" in codes
    assert f"{year - 1}-{year}-1" in codes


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


_JW_ROW = {
    "ndzy_name": "major",
    "xs_name": "student",
    "sdxf": 12,
    "countnum": 4,
    "pjxfjd": 3.9,
    "pm": 1,
}
_JW_COOKIES = {"SESSION": "s", "token": "t"}


def _stub_transport(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
) -> None:
    real_client = httpx.AsyncClient

    def factory(**kwargs: object) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(handler)  # pyright: ignore[reportArgumentType]
        return real_client(**kwargs)  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(httpx, "AsyncClient", factory)


async def test_cookie_check_reports_a_valid_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_transport(
        monkeypatch,
        lambda _request: httpx.Response(200, json={"data": [_JW_ROW]}),
    )
    check = await check_cookies_detailed(_JW_COOKIES, "jw")
    assert check.state is SessionState.VALID


async def test_cookie_check_calls_a_timeout_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The bug this guards: a timed-out check used to read as an expired session."""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    _stub_transport(monkeypatch, handler)
    check = await check_cookies_detailed(_JW_COOKIES, "jw")
    assert check.state is SessionState.UNREACHABLE


async def test_cookie_check_calls_a_server_error_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_transport(monkeypatch, lambda _request: httpx.Response(502))
    check = await check_cookies_detailed(_JW_COOKIES, "jw")
    assert check.state is SessionState.UNREACHABLE


async def test_cookie_check_calls_a_rejected_session_expired(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_transport(monkeypatch, lambda _request: httpx.Response(403))
    check = await check_cookies_detailed(_JW_COOKIES, "jw")
    assert check.state is SessionState.EXPIRED


async def test_cookie_check_calls_an_empty_body_expired(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 200 with no rows is how the academic system answers a dead session."""
    _stub_transport(
        monkeypatch,
        lambda _request: httpx.Response(200, json={"data": []}),
    )
    check = await check_cookies_detailed(_JW_COOKIES, "jw")
    assert check.state is SessionState.EXPIRED


async def test_cookie_check_without_cookies_never_hits_the_network() -> None:
    check = await check_cookies_detailed({}, "jw")
    assert check.state is SessionState.EXPIRED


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


async def test_the_derived_flags_still_agree_with_the_state() -> None:
    """`valid` and `reachable` are conveniences now, not the source of truth."""
    assert CookieCheck(state=SessionState.VALID, message="who").valid
    assert not CookieCheck(state=SessionState.EXPIRED).valid
    # The distinction the whole enum exists for: a dead session was reachable.
    assert CookieCheck(state=SessionState.EXPIRED).reachable
    assert not CookieCheck(state=SessionState.UNREACHABLE).reachable
