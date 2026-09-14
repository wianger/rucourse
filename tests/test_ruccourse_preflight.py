"""What must be true before a night of requests is worth starting.

The severities carry the whole argument. A run left alone for eight hours
cannot ask anything, so every fault it could have caught at the start is a
fault it discovers at dawn -- which is why the stale-semester case, which used
to be a warning in one command and absent from the other, is fatal here.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest
from cookie_checks import always_invalid, always_valid, unreachable
from ruccourse import preflight as preflight_module
from ruccourse.paths import CoursePaths
from ruccourse.preflight import PreFlight, Severity
from ruccourse.settings import CourseSettings
from ruclogin import gen_semester_codes

CURRENT_SEMESTER = gen_semester_codes().split(",")[-1]


class StubLoginSession:
    def __init__(self, cookies: dict[str, str]) -> None:
        self.cookies = cookies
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
    return paths


def _preflight(
    paths: CoursePaths,
    *,
    cookies: dict[str, str] | None = None,
    **overrides: Any,
) -> PreFlight:
    return PreFlight(
        paths=paths,
        settings=CourseSettings(silent=True, **overrides),
        login_session=cast(
            Any, StubLoginSession(cookies if cookies is not None else {})
        ),
    )


def _finding(report: Any, name: str) -> Any:
    return next(finding for finding in report.findings if finding.name == name)


def test_an_empty_course_list_blocks_a_run(tmp_path: Path) -> None:
    report = _preflight(_paths(tmp_path)).offline()

    assert report.sound is False
    assert _finding(report, "courses").blocks_a_run is True


def test_a_course_missing_the_fields_a_request_needs_blocks_a_run(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path, [{"ktmc_name": "c"}])

    report = _preflight(paths).offline()

    assert _finding(report, "course payloads").blocks_a_run is True


def test_a_mixed_semester_list_blocks_a_run(tmp_path: Path) -> None:
    paths = _paths(
        tmp_path,
        [
            {"ktmc_name": "a", "jczy013id": CURRENT_SEMESTER},
            {"ktmc_name": "b", "jczy013id": "2019-2020-1"},
        ],
    )

    report = _preflight(paths).offline()

    assert _finding(report, "one semester").blocks_a_run is True


def test_a_stale_semester_blocks_a_run_rather_than_warning(tmp_path: Path) -> None:
    """It passes every other check and is then refused every request all night.

    This was a warning in `check` and absent from `doctor`, which is exactly
    the divergence one PreFlight exists to prevent.
    """
    paths = _paths(tmp_path, [{"ktmc_name": "a", "jczy013id": "2019-2020-1"}])

    finding = _finding(_preflight(paths).offline(), "current semester")

    assert finding.blocks_a_run is True
    assert finding.severity is Severity.FATAL


def test_a_current_semester_passes(tmp_path: Path) -> None:
    paths = _paths(tmp_path, [{"ktmc_name": "a", "jczy013id": CURRENT_SEMESTER}])

    assert _finding(_preflight(paths).offline(), "current semester").ok is True


def test_missing_headers_are_survivable(tmp_path: Path) -> None:
    """A default User-Agent still wins seats; it is worth saying, not stopping."""
    paths = _paths(tmp_path, [{"ktmc_name": "a", "jczy013id": CURRENT_SEMESTER}])
    paths.headers_file.unlink()

    finding = _finding(_preflight(paths).offline(), "headers")

    assert finding.ok is False
    assert finding.severity is Severity.ADVISORY
    assert finding.blocks_a_run is False


def test_doctor_names_where_notifications_go_but_never_the_key(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path, [{"ktmc_name": "a", "jczy013id": CURRENT_SEMESTER}])

    quiet = _finding(_preflight(paths).offline(), "notifications")
    assert quiet.ok is True
    assert "chime is the only signal" in quiet.detail

    loud = _finding(
        _preflight(paths, notify_url="https://api.day.app/SECRET/{text}").offline(),
        "notifications",
    )
    assert "api.day.app" in loud.detail
    assert "SECRET" not in loud.detail

    half = _finding(
        _preflight(paths, notify_email="me@qq.com", smtp_host="smtp.qq.com").offline(),
        "notifications",
    )
    assert half.ok is False
    assert half.blocks_a_run is False
    assert "smtp_user, smtp_password" in half.detail

    both = _finding(
        _preflight(
            paths,
            notify_url="https://api.day.app/SECRET/{text}",
            notify_email="me@qq.com",
            smtp_host="smtp.qq.com",
            smtp_user="me@qq.com",
            smtp_password="AUTHCODE",
        ).offline(),
        "notifications",
    )
    assert "api.day.app and me@qq.com" in both.detail
    assert "AUTHCODE" not in both.detail


def test_a_rate_near_the_hard_limit_is_only_advised_against(tmp_path: Path) -> None:
    paths = _paths(tmp_path, [{"ktmc_name": "a", "jczy013id": CURRENT_SEMESTER}])

    report = _preflight(
        paths, requests_per_second=CourseSettings.HARD_LIMIT * 0.95
    ).offline()

    assert _finding(report, "request rate").blocks_a_run is False
    assert _finding(report, "request rate") in report.advisories


async def test_it_never_opens_a_browser_when_signed_out(tmp_path: Path) -> None:
    """A pre-flight is read-only; it must not start an interactive login."""
    paths = _paths(tmp_path, [{"ktmc_name": "a", "jczy013id": CURRENT_SEMESTER}])
    preflight = _preflight(paths, cookies={})
    session = cast(Any, preflight.login_session)

    report = await preflight.online()

    assert session.interactive_calls == 0
    assert _finding(report, "session").blocks_a_run is True


async def test_it_blames_the_network_when_it_cannot_reach_the_server(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ "Sign in again" is the wrong advice when the session was never asked."""
    paths = _paths(tmp_path, [{"ktmc_name": "a", "jczy013id": CURRENT_SEMESTER}])
    monkeypatch.setattr(preflight_module, "check_cookies_detailed", unreachable)

    report = await _preflight(paths, cookies={"SESSION": "s"}).online()

    finding = _finding(report, "session")
    assert finding.blocks_a_run is True
    assert "reach" in finding.detail
    assert report.reached_the_server is False


async def test_it_reports_a_rejected_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = _paths(tmp_path, [{"ktmc_name": "a", "jczy013id": CURRENT_SEMESTER}])
    monkeypatch.setattr(preflight_module, "check_cookies_detailed", always_invalid)

    report = await _preflight(paths, cookies={"SESSION": "s"}).online()

    finding = _finding(report, "session")
    assert finding.blocks_a_run is True
    assert "expired" in finding.detail
    assert report.reached_the_server is True


async def test_a_sound_setup_is_sound(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = _paths(tmp_path, [{"ktmc_name": "a", "jczy013id": CURRENT_SEMESTER}])
    paths.login_paths.storage_state_path("jw").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(preflight_module, "check_cookies_detailed", always_valid)

    report = await _preflight(paths, cookies={"SESSION": "s"}).online()

    assert report.blockers == []
    assert report.sound is True


def test_a_corrupt_course_file_is_named_not_mistaken_for_an_empty_one(
    tmp_path: Path,
) -> None:
    """ "No captured courses" sends the reader to capture; a file that is
    there but broken deserves to be told about."""
    paths = _paths(tmp_path)
    paths.courses_file.write_text("[{", encoding="utf-8")
    report = _preflight(paths).offline()

    finding = _finding(report, "courses")
    assert finding.blocks_a_run is True
    assert "Malformed" in finding.detail
    assert str(paths.courses_file) in finding.detail
