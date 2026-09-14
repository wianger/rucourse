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
    gen_semester_codes,
)

from .course import NAME_FIELD, SEMESTER_FIELD, Course
from .courses import load_courses
from .notify import Notifier, email_route
from .paths import CoursePaths
from .settings import CourseSettings

LOGGER = logging.getLogger("ruccourse")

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
    reached_the_server: bool = False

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
    run inside an event loop, and the app's pre-flight is inside one.
    """
    if find_spec("playwright") is None:
        return "playwright is not installed; a mid-run re-login would fail"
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
        return "the chromium browser is not downloaded; a mid-run re-login would fail"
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
        session, reached = await self._session_findings()
        return PreFlightReport(
            findings=[*report.findings, *session],
            reached_the_server=reached,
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
                    name="courses",
                    ok=False,
                    severity=Severity.FATAL,
                    detail=unreadable
                    or f"No captured courses in {self.paths.courses_file}",
                    remedy="ruccourse collect",
                )
            ]
        findings = [
            Finding(
                name="courses",
                ok=True,
                severity=Severity.FATAL,
                detail=f"{len(courses)} captured",
            )
        ]
        incomplete = [
            course.row
            for course in courses
            if not course.name or not course.semester_code
        ]
        findings.append(
            Finding(
                name="course payloads",
                ok=not incomplete,
                severity=Severity.FATAL,
                detail=(
                    f"Entries {incomplete} are missing {NAME_FIELD} or {SEMESTER_FIELD}"
                    if incomplete
                    else "every course carries the fields a request needs"
                ),
                remedy="ruccourse collect",
            )
        )
        codes = sorted(
            {course.semester_code for course in courses if course.semester_code}
        )
        findings.append(
            Finding(
                name="one semester",
                ok=len(codes) <= 1,
                severity=Severity.FATAL,
                detail=(
                    f"The list mixes semesters ({', '.join(codes)})"
                    if len(codes) > 1
                    else (codes[0] if codes else "none")
                ),
                remedy="ruccourse collect",
            )
        )
        # Fatal, not advisory. A list for last year passes every other check --
        # the session is good, the payloads are complete -- and is then refused
        # every request until morning. `--force` covers the other direction,
        # where the calendar is wrong about the term rather than the user.
        current = gen_semester_codes().split(",")
        stale = [code for code in codes if code not in current]
        findings.append(
            Finding(
                name="current semester",
                ok=not stale,
                severity=Severity.FATAL,
                detail=(
                    f"{', '.join(stale)} is not a current semester code"
                    if stale
                    else "the list is for a semester now being selected"
                ),
                remedy="ruccourse collect (or --force if the calendar is wrong)",
            )
        )
        return findings

    def _session_file_findings(self) -> list[Finding]:
        state = self.paths.login_paths.storage_state_path(DOMAIN)
        return [
            Finding(
                name="saved session",
                ok=state.exists(),
                severity=Severity.FATAL,
                detail=str(state) if state.exists() else "no saved session",
                remedy="ruccourse login",
            ),
            Finding(
                name="headers",
                ok=self.paths.headers_file.exists(),
                severity=Severity.ADVISORY,
                detail=(
                    "captured"
                    if self.paths.headers_file.exists()
                    else "none captured; a default User-Agent will be used"
                ),
                remedy="ruccourse collect",
            ),
        ]

    def _settings_findings(self) -> list[Finding]:
        limit = self.settings.HARD_LIMIT
        notifier = Notifier.from_settings(self.settings)
        email = email_route(self.settings)
        half_done = email is not None and not email.complete
        rate = self.settings.requests_per_second
        # A rate *above* the limit never gets this far: the settings refuse
        # to load. Close to it is worth a word.
        return [
            Finding(
                name="request rate",
                ok=rate <= limit * 0.8,
                severity=Severity.ADVISORY,
                detail=(
                    f"{rate} req/s is close to the hard limit of {limit}; "
                    "the academic system refuses what it cannot keep up with"
                    if rate > limit * 0.8
                    else f"{rate} req/s"
                ),
                remedy="lower requests_per_second",
            ),
            Finding(
                name="round interval",
                # Unreachable through the settings, which refuse to load an
                # interval that does not divide 60 -- rounds are placed by
                # minute-of-hour and that resets on the hour. Reported anyway,
                # because the rhythm is what the user came here to confirm.
                ok=60 % self.settings.round_interval_minutes == 0,
                severity=Severity.FATAL,
                detail=(
                    f"every {self.settings.round_interval_minutes}min, "
                    f"{self.settings.round_window_seconds}s per round"
                ),
                remedy="set round_interval_minutes to a divisor of 60",
            ),
            Finding(
                name="notifications",
                ok=not half_done,
                severity=Severity.ADVISORY,
                # Hosts and addresses only: a Bark key is the rest of the URL,
                # and the SMTP password is never anyone's business here.
                detail=(
                    f"notify_email is set but {', '.join(email.missing)} "
                    "is not; no email will be sent"
                    if half_done and email is not None
                    else "a seat won, a lost session and the summary go to "
                    + " and ".join(notifier.destinations)
                    if notifier.enabled
                    else "none; the chime is the only signal "
                    "(config notify_url … or notify_email …)"
                ),
                remedy=(
                    f"config {email.missing[0]} …"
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
                name="browser",
                ok=browser is None,
                severity=Severity.ADVISORY,
                detail=browser or "playwright and its chromium are installed",
                remedy="uv run playwright install chromium",
            ),
            Finding(
                name="log directory",
                ok=writable,
                severity=Severity.ADVISORY,
                detail=str(self.paths.log_dir)
                + ("" if writable else " is not writable"),
                remedy="check the directory's permissions",
            ),
        ]

    # --- online ----------------------------------------------------------

    async def _session_findings(self) -> tuple[list[Finding], bool]:
        cookies = await self.login_session.saved_session(DOMAIN)
        if not cookies:
            return [
                Finding(
                    name="session",
                    ok=False,
                    severity=Severity.FATAL,
                    detail="not authenticated against the academic system",
                    remedy="ruccourse login",
                )
            ], False
        check = await check_cookies_detailed(
            cookies,
            DOMAIN,
            timeout=self.settings.session_check_timeout_seconds,
        )
        if check.state is SessionState.UNREACHABLE:
            # Sending the user off to sign in again would be the wrong advice:
            # the saved session was never given a chance to prove itself.
            return [
                Finding(
                    name="session",
                    ok=False,
                    severity=Severity.FATAL,
                    detail="could not reach the academic system to verify it",
                    remedy="check the network (or the VPN) and try again",
                )
            ], False
        if check.state is SessionState.EXPIRED:
            return [
                Finding(
                    name="session",
                    ok=False,
                    severity=Severity.FATAL,
                    detail="the saved session has expired",
                    remedy="ruccourse login",
                )
            ], True
        return [
            Finding(
                name="session",
                ok=True,
                severity=Severity.FATAL,
                detail=check.message or "accepted by the academic system",
            )
        ], True
