from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import dataclass
from enum import Enum
from importlib.util import find_spec
from pathlib import Path
from typing import cast

from ruclogin import (
    LoginSession,
    SessionState,
    check_cookies_detailed,
    get_username_and_password,
)

from .course import NAME_FIELD, SEMESTER_FIELD, Course
from .courses import load_courses
from .notify import Notifier, email_route
from .paths import CoursePaths
from .semesters import selectable_code
from .session import CHECK_TIMEOUT_SECONDS
from .settings import CourseSettings

LOGGER = logging.getLogger("rucourse")

DOMAIN = "jw"


class Severity(Enum):
    """How much a failed check matters."""

    FATAL = "fatal"
    """The night is already lost; starting would only waste it."""
    ADVISORY = "advisory"
    """Worth knowing, but a run can still win a seat."""


@dataclass(frozen=True, slots=True)
class Finding:
    name: str
    ok: bool
    severity: Severity
    detail: str
    remedy: str = ""

    @property
    def blocks_a_run(self) -> bool:
        return not self.ok and self.severity is Severity.FATAL


@dataclass(frozen=True, slots=True)
class PreFlightReport:
    findings: list[Finding]
    session_valid: bool = False
    """The server accepted the saved session just now."""

    @property
    def blockers(self) -> list[Finding]:
        return [finding for finding in self.findings if finding.blocks_a_run]

    @property
    def advisories(self) -> list[Finding]:
        return [
            finding
            for finding in self.findings
            if not finding.ok and finding.severity is Severity.ADVISORY
        ]

    @property
    def sound(self) -> bool:
        return not self.blockers


def _browser_state() -> str | None:
    """What is missing for a browser to open, or None when nothing is.

    Read from the files, not by starting Playwright: its sync API refuses to
    run inside an event loop, and a run's pre-flight is inside one.
    """
    if find_spec("playwright") is None:
        return "没有安装 playwright，运行中需要重新登录时会失败"
    import playwright

    manifest = Path(playwright.__file__).parent / "driver" / "package" / "browsers.json"
    try:
        listed = cast(
            list[dict[str, str]], json.loads(manifest.read_text())["browsers"]
        )
        revision = next(b["revision"] for b in listed if b["name"] == "chromium")
    except (OSError, KeyError, StopIteration, ValueError):
        return None  # a Playwright laid out differently; not this check's call
    cache = os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or _default_browsers_dir()
    if not (Path(cache).expanduser() / f"chromium-{revision}").exists():
        return "没有下载 chromium 浏览器，运行中需要重新登录时会失败"
    return None


def _default_browsers_dir() -> str:
    if sys.platform == "win32":
        return os.path.join(os.environ.get("LOCALAPPDATA", ""), "ms-playwright")
    if sys.platform == "darwin":
        return "~/Library/Caches/ms-playwright"
    return "~/.cache/ms-playwright"


class PreFlight:
    """Everything that must be true before a night of requests is worth starting.

    One object behind three entry points -- `doctor`, `check`, and the start of
    `run` -- because three code paths that each decide for themselves whether a
    setup is sound will disagree. They did: the semester check lived in one of
    them and not the other, so a course list for last year passed `doctor`
    cleanly and was then refused every request until morning.

    The severities are the whole design. A run left alone for eight hours
    cannot ask anything, so a fault it could have caught at the start is a
    fault it discovers at dawn. Anything that guarantees the night wins nothing
    is fatal and stops the run; anything survivable is said once and stepped
    over.
    """

    def __init__(
        self,
        *,
        paths: CoursePaths,
        settings: CourseSettings,
        login_session: LoginSession | None = None,
    ) -> None:
        self.paths = paths
        self.settings = settings
        self.login_session = login_session or LoginSession(paths=paths.login_paths)

    def offline(self) -> PreFlightReport:
        """What can be known from files and installed packages alone.

        Nothing is sent anywhere, so this says nothing about whether the saved
        session is still any good -- only that there is one.
        """
        courses, unreadable = self._load_courses()
        return PreFlightReport(
            findings=[
                *self._course_findings(courses, unreadable),
                *self._session_file_findings(),
                *self._settings_findings(),
                *self._environment_findings(),
            ]
        )

    async def online(self) -> PreFlightReport:
        """Everything `offline` knows, plus whether the server still accepts us."""
        report = self.offline()
        session, valid = await self._session_findings()
        return PreFlightReport(
            findings=[*report.findings, *session],
            session_valid=valid,
        )

    # --- offline ---------------------------------------------------------

    def _load_courses(self) -> tuple[list[Course], str | None]:
        """The list, or why it could not be read: a file that is there but
        broken is a different finding from one that was never captured."""
        try:
            return load_courses(self.paths), None
        except ValueError as exc:
            return [], str(exc)

    def _course_findings(
        self, courses: list[Course], unreadable: str | None = None
    ) -> list[Finding]:
        if not courses:
            return [
                Finding(
                    name="课程",
                    ok=False,
                    severity=Severity.FATAL,
                    detail=unreadable or f"{self.paths.courses_file} 里没有课程",
                    remedy="rucourse collect",
                )
            ]
        findings = [
            Finding(
                name="课程",
                ok=True,
                severity=Severity.FATAL,
                detail=f"已抓取 {len(courses)} 门",
            )
        ]
        incomplete = [
            course.row
            for course in courses
            if not course.name or not course.semester_code
        ]
        findings.append(
            Finding(
                name="选课请求",
                ok=not incomplete,
                severity=Severity.FATAL,
                detail=(
                    f"第 {incomplete} 条缺少 {NAME_FIELD} 或 {SEMESTER_FIELD}"
                    if incomplete
                    else "每门课都有请求需要的字段"
                ),
                remedy="rucourse collect",
            )
        )
        codes = sorted(
            {course.semester_code for course in courses if course.semester_code}
        )
        findings.append(
            Finding(
                name="学期一致",
                ok=len(codes) <= 1,
                severity=Severity.FATAL,
                detail=(
                    f"列表里混有多个学期（{'、'.join(codes)}）"
                    if len(codes) > 1
                    else (codes[0] if codes else "无")
                ),
                remedy="rucourse collect",
            )
        )
        # Fatal, not advisory. A list for another semester passes every other check --
        # the session is good, the payloads are complete -- and is then refused
        # every request until morning. `--force` covers the other direction,
        # where the calendar is wrong about the term rather than the user.
        current = selectable_code()
        stale = [code for code in codes if code != current]
        findings.append(
            Finding(
                name="当前学期",
                ok=not stale,
                severity=Severity.FATAL,
                detail=(
                    f"{'、'.join(stale)} 现在不在选课期"
                    if stale
                    else "列表是正在选课的学期"
                ),
                remedy="rucourse collect（学期判断有误时可加 --force）",
            )
        )
        return findings

    def _session_file_findings(self) -> list[Finding]:
        username, password = get_username_and_password(self.paths.login_paths)
        saved = bool(username and password)
        return [
            # Without them a session that expires mid-run cannot be renewed,
            # and the run stops within two hours. An expired session itself
            # is no reason not to start: the run signs in again.
            Finding(
                name="学号密码",
                ok=saved,
                severity=Severity.FATAL,
                detail="已保存" if saved else "没有保存，登录过期后没法自动重新登录",
                remedy="rucourse login",
            ),
            Finding(
                name="请求头",
                ok=self.paths.headers_file.exists(),
                severity=Severity.ADVISORY,
                detail=(
                    "已抓取"
                    if self.paths.headers_file.exists()
                    else "没有抓到，将使用默认 User-Agent"
                ),
                remedy="rucourse collect",
            ),
        ]

    def _settings_findings(self) -> list[Finding]:
        notifier = Notifier.from_settings(self.settings)
        email = email_route(self.settings)
        half_done = email is not None and not email.complete
        return [
            Finding(
                name="通知",
                ok=not half_done,
                severity=Severity.ADVISORY,
                # Hosts and addresses only: a Bark key is the rest of the URL,
                # and the SMTP password is never anyone's business here.
                detail=(
                    f"设置了 notify_email，但没有设置 {'、'.join(email.missing)}，"
                    "不会发邮件"
                    if half_done and email is not None
                    else "选上课、登录失效和结束汇总会发到 "
                    + " 和 ".join(notifier.destinations)
                    if notifier.enabled
                    else "没有设置，选上课时只在终端里显示"
                    "（config set notify_url … 或 notify_email …）"
                ),
                remedy=(
                    f"config set {email.missing[0]} …"
                    if half_done and email is not None
                    else ""
                ),
            ),
        ]

    def _environment_findings(self) -> list[Finding]:
        writable = os.access(self.paths.log_dir, os.W_OK)
        # Only signing in needs a browser. A run that already has a session
        # never opens one -- until the session expires mid-night, which is
        # when this stops being advisory. The package installing is the
        # first-run surprise; the browser it has to download is the second.
        browser = _browser_state()
        return [
            Finding(
                name="浏览器",
                ok=browser is None,
                severity=Severity.ADVISORY,
                detail=browser or "已安装 playwright 和 chromium",
                remedy="uv run playwright install chromium",
            ),
            Finding(
                name="日志目录",
                ok=writable,
                severity=Severity.ADVISORY,
                detail=str(self.paths.log_dir) + ("" if writable else " 不可写"),
                remedy="检查目录权限",
            ),
        ]

    # --- online ----------------------------------------------------------

    async def _session_findings(self) -> tuple[list[Finding], bool]:
        """Advisory only: the run signs in again, and waits out a server
        that does not answer."""
        cookies = await self.login_session.saved_session(DOMAIN)
        if not cookies:
            return [
                Finding(
                    name="登录",
                    ok=False,
                    severity=Severity.ADVISORY,
                    detail="还没有登录，启动时会自动登录",
                    remedy="rucourse login",
                )
            ], False
        check = await check_cookies_detailed(
            cookies,
            DOMAIN,
            timeout=CHECK_TIMEOUT_SECONDS,
        )
        if check.state is SessionState.UNREACHABLE:
            # Sending the user off to sign in again would be the wrong advice:
            # the saved session was never given a chance to prove itself.
            return [
                Finding(
                    name="登录",
                    ok=False,
                    severity=Severity.ADVISORY,
                    detail="连不上教务系统，启动后会继续尝试",
                    remedy="检查网络（或 VPN）",
                )
            ], False
        if check.state is SessionState.EXPIRED:
            return [
                Finding(
                    name="登录",
                    ok=False,
                    severity=Severity.ADVISORY,
                    detail="登录已失效，启动时会自动重新登录",
                    remedy="rucourse login",
                )
            ], False
        return [
            Finding(
                name="登录",
                ok=True,
                severity=Severity.FATAL,
                detail=check.message or "教务系统认可当前登录",
            )
        ], True
