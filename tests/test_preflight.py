"""What must be true before a night of requests is worth starting.

The severities carry the whole argument. A run left alone for eight hours
cannot ask anything, so every fault it could have caught at the start is a
fault it discovers at dawn -- which is why the stale-semester case, which used
to be a warning in one command and absent from the other, is fatal here.
"""

import json
from pathlib import Path
from typing import Any, cast

import pytest
from cookie_checks import always_invalid, always_valid, unreachable
from ruclogin import update_username_and_password
from ruclogin.settings import load_settings as load_login_settings

from rucourse import preflight as preflight_module
from rucourse.paths import CoursePaths
from rucourse.preflight import PreFlight, Severity
from rucourse.semesters import selectable_code
from rucourse.settings import CourseSettings

CURRENT_SEMESTER = selectable_code()


class StubLoginSession:
    def __init__(self, cookies: dict[str, str], settings: Any = None) -> None:
        self.cookies = cookies
        self.settings = settings
        self.interactive_calls = 0

    async def saved_session(self, domain: str = "v") -> dict[str, str] | None:
        del domain
        return dict(self.cookies) or None

    async def ensure_session(self, domain: str = "v") -> dict[str, str]:
        del domain
        self.interactive_calls += 1
        return dict(self.cookies)


def _paths(tmp_path: Path, courses: list[dict[str, Any]] | None = None) -> CoursePaths:
    paths = CoursePaths.create(tmp_path)
    paths.ensure()
    if courses is not None:
        paths.courses_file.write_text(json.dumps(courses), encoding="utf-8")
    paths.headers_file.write_text(json.dumps({"User-Agent": "ua"}), encoding="utf-8")
    update_username_and_password("2021201212", "secret", paths=paths.login_paths)
    return paths


def _preflight(
    paths: CoursePaths,
    *,
    cookies: dict[str, str] | None = None,
    **overrides: Any,
) -> PreFlight:
    return PreFlight(
        paths=paths,
        settings=CourseSettings(**overrides),
        login_session=cast(
            Any,
            StubLoginSession(
                cookies if cookies is not None else {},
                load_login_settings(paths.login_paths),
            ),
        ),
    )


def _finding(report: Any, name: str) -> Any:
    return next(finding for finding in report.findings if finding.name == name)


def test_an_empty_course_list_blocks_a_run(tmp_path: Path) -> None:
    report = _preflight(_paths(tmp_path)).offline()

    assert report.sound is False
    assert _finding(report, "课程").blocks_a_run is True


def test_a_course_missing_its_semester_blocks_a_run(tmp_path: Path) -> None:
    paths = _paths(
        tmp_path,
        [{"ktmc_name": "a"}, {"ktmc_name": "b", "jczy013id": "x"}, {"ktmc_name": "c"}],
    )

    report = _preflight(paths).offline()

    finding = _finding(report, "选课请求")
    assert finding.blocks_a_run is True
    assert finding.detail == "第 1、3 条缺少学期字段 jczy013id"


def test_a_mixed_semester_list_blocks_a_run(tmp_path: Path) -> None:
    paths = _paths(
        tmp_path,
        [
            {"ktmc_name": "a", "jczy013id": CURRENT_SEMESTER},
            {"ktmc_name": "b", "jczy013id": "2019-2020-1"},
        ],
    )

    finding = _finding(_preflight(paths).offline(), "当前学期")

    assert finding.blocks_a_run is True
    assert finding.detail == "2019-2020-1 现在不在选课期"


def test_a_stale_semester_blocks_a_run_rather_than_warning(tmp_path: Path) -> None:
    """It passes every other check and is then refused every request all night."""
    paths = _paths(tmp_path, [{"ktmc_name": "a", "jczy013id": "2019-2020-1"}])

    finding = _finding(_preflight(paths).offline(), "当前学期")

    assert finding.blocks_a_run is True
    assert finding.severity is Severity.FATAL


def test_a_current_semester_passes(tmp_path: Path) -> None:
    paths = _paths(tmp_path, [{"ktmc_name": "a", "jczy013id": CURRENT_SEMESTER}])

    assert _finding(_preflight(paths).offline(), "当前学期").ok is True


def test_missing_headers_are_survivable(tmp_path: Path) -> None:
    """A default User-Agent still wins seats; it is worth saying, not stopping."""
    paths = _paths(tmp_path, [{"ktmc_name": "a", "jczy013id": CURRENT_SEMESTER}])
    paths.headers_file.unlink()

    finding = _finding(_preflight(paths).offline(), "请求头")

    assert finding.ok is False
    assert finding.severity is Severity.ADVISORY
    assert finding.blocks_a_run is False


def test_doctor_names_where_notifications_go_but_never_the_password(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path, [{"ktmc_name": "a", "jczy013id": CURRENT_SEMESTER}])

    quiet = _finding(_preflight(paths).offline(), "通知")
    assert quiet.ok is True
    assert "只在终端里显示" in quiet.detail

    half = _finding(
        _preflight(paths, notify_email="me@qq.com", smtp_host="smtp.qq.com").offline(),
        "通知",
    )
    assert half.ok is False
    assert half.blocks_a_run is False
    assert "smtp_user、smtp_password" in half.detail

    both = _finding(
        _preflight(
            paths,
            notify_email="me@qq.com",
            smtp_host="smtp.qq.com",
            smtp_user="me@qq.com",
            smtp_password="AUTHCODE",
        ).offline(),
        "通知",
    )
    assert "me@qq.com" in both.detail
    assert "AUTHCODE" not in both.detail


async def test_it_never_opens_a_browser_when_signed_out(tmp_path: Path) -> None:
    """A pre-flight is read-only; it must not start an interactive login."""
    paths = _paths(tmp_path, [{"ktmc_name": "a", "jczy013id": CURRENT_SEMESTER}])
    preflight = _preflight(paths, cookies={})
    session = cast(Any, preflight.login_session)

    report = await preflight.online()

    assert session.interactive_calls == 0
    # The run signs in by itself.
    assert _finding(report, "登录").blocks_a_run is False


async def test_it_blames_the_network_when_it_cannot_reach_the_server(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ "Sign in again" is the wrong advice when the session was never asked."""
    paths = _paths(tmp_path, [{"ktmc_name": "a", "jczy013id": CURRENT_SEMESTER}])
    monkeypatch.setattr(preflight_module, "check_cookies_detailed", unreachable)

    report = await _preflight(paths, cookies={"SESSION": "s"}).online()

    finding = _finding(report, "登录")
    assert finding.blocks_a_run is False
    assert "连不上" in finding.detail
    assert report.session_valid is False


async def test_it_reports_a_rejected_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = _paths(tmp_path, [{"ktmc_name": "a", "jczy013id": CURRENT_SEMESTER}])
    monkeypatch.setattr(preflight_module, "check_cookies_detailed", always_invalid)

    report = await _preflight(paths, cookies={"SESSION": "s"}).online()

    finding = _finding(report, "登录")
    assert finding.blocks_a_run is False
    assert "失效" in finding.detail
    assert report.session_valid is False


async def test_a_sound_setup_is_sound(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = _paths(tmp_path, [{"ktmc_name": "a", "jczy013id": CURRENT_SEMESTER}])
    paths.login_paths.storage_state_path("jw").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(preflight_module, "check_cookies_detailed", always_valid)
    monkeypatch.setattr(preflight_module, "_browser_state", lambda _name: None)

    report = await _preflight(paths, cookies={"SESSION": "s"}).online()

    assert report.blockers == []
    assert report.sound is True
    assert report.session_valid is True


def test_without_saved_credentials_a_run_cannot_start(tmp_path: Path) -> None:
    """Nothing could sign in again when the session expires, within two hours."""
    paths = _paths(tmp_path, [{"ktmc_name": "a", "jczy013id": CURRENT_SEMESTER}])
    paths.login_paths.config_file.unlink()

    finding = _finding(_preflight(paths).offline(), "学号密码")

    assert finding.blocks_a_run is True
    assert finding.remedy == "rucourse login"


def test_a_corrupt_course_file_is_named_not_mistaken_for_an_empty_one(
    tmp_path: Path,
) -> None:
    """ "No captured courses" sends the reader to capture; a file that is
    there but broken deserves to be told about."""
    paths = _paths(tmp_path)
    paths.courses_file.write_text("[{", encoding="utf-8")
    report = _preflight(paths).offline()

    finding = _finding(report, "课程")
    assert finding.blocks_a_run is True
    assert "格式有误" in finding.detail
    assert str(paths.courses_file) in finding.detail


def test_a_missing_browser_blocks_a_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every night signs in again; without a browser each try would fail."""
    from ruclogin.settings import LoginSettings, write_settings

    paths = _paths(tmp_path, [{"ktmc_name": "a", "jczy013id": CURRENT_SEMESTER}])
    write_settings(LoginSettings(browser="firefox"), paths.login_paths)
    asked: list[str] = []

    def missing(name: str) -> str:
        asked.append(name)
        return f"没有下载 {name} 浏览器"

    monkeypatch.setattr(preflight_module, "_browser_state", missing)

    finding = _finding(_preflight(paths).offline(), "浏览器")

    assert asked == ["firefox"]
    assert finding.blocks_a_run is True
    assert finding.remedy == "uv run playwright install firefox"
