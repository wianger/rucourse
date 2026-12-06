from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from rich.text import Text

from . import theme
from .frame import closing_panel, format_duration
from .ledger import Ledger
from .mail import Mail, Section, Tone
from .notify import Notifier
from .outcome import Outcome, Reply
from .ui import RunDashboard

if TYPE_CHECKING:
    from .runner import RunOutcome

LOGGER = logging.getLogger("rucourse")


class RunReporter:
    """Everything the run says about itself: to the log, screen and inbox."""

    def __init__(
        self,
        *,
        ledger: Ledger,
        dashboard: RunDashboard,
        notifier: Notifier | None = None,
    ) -> None:
        self.ledger = ledger
        self.dashboard = dashboard
        self.notifier = notifier or Notifier()
        self._known_codes: set[str] = set()

    def end_round(self, sent: int) -> None:
        """One line per Round, so the morning terminal reads as a timeline."""
        line = (
            f"第 {self.ledger.rounds} 轮：发出 {sent} 个，"
            f"{self.ledger.round_breakdown()}"
        )
        LOGGER.info(line)
        self.dashboard.say(
            Text(f"{self.dashboard.clock.now():%H:%M:%S}  {line}", theme.STYLE_DIM)
        )

    def note(self, reply: Reply) -> None:
        """Say something the first time a reply we have no rule for shows up."""
        if (
            reply.outcome is Outcome.UNRECOGNISED
            and reply.error_code not in self._known_codes
        ):
            self._known_codes.add(reply.error_code)
            LOGGER.warning(
                "不认识的 errorCode %r，完整回复：%s",
                reply.error_code,
                reply.response,
            )

    def announce(self, reply: Reply, *, removed: bool, won: bool) -> None:
        """Say what became of a course, once, when it is finished with."""
        if removed or won:
            LOGGER.info(reply.message)
        if won:
            self.dashboard.say(
                Text(f"{theme.OK} 选上了 {reply.course_name}", theme.STYLE_OK)
            )
            self.notifier.send(
                Mail(
                    f"选上了 {reply.course_name}",
                    Tone.GOOD,
                    body=("已经在你的课表里，不会再为它发请求。",),
                )
            )

    def summary(self, outcome: RunOutcome) -> None:
        text = summary_text(outcome)
        LOGGER.info(text)
        for name, requests, breakdown in outcome.per_course:
            LOGGER.info("%s：%s 个请求，%s", name, requests, breakdown)
        self.notifier.send(summary_mail(outcome))
        # Nothing is left to stall, so wait for the summary to go out.
        self.notifier.wait()
        self.dashboard.console.print(closing_panel(outcome))


def summary_text(outcome: RunOutcome) -> str:
    """The closing panel's first lines, as an email carries them."""
    parts = [
        f"已停止：{outcome.reason} · {format_duration(outcome.elapsed)} 内发出 "
        f"{outcome.requests} 个请求"
    ]
    if outcome.error:
        parts.append(outcome.error)
    if outcome.selected:
        parts.append("选上了 " + "、".join(outcome.selected))
    if outcome.pending:
        parts.append("还没选上 " + "、".join(outcome.pending))
    if outcome.dropped:
        parts.append("停止尝试 " + _dropped(outcome.dropped))
    return "\n".join(parts)


def _dropped(dropped: list[tuple[str, str]]) -> str:
    return "、".join(f"{name}（{why}）" for name, why in dropped)


def summary_mail(outcome: RunOutcome) -> Mail:
    """The night in one email: what was won, what was not, and what each got.

    A run stopped by an error says so here, in red and first: nobody is
    watching, and a separate alarm would be a second email about one stop.
    """
    sections = []
    if outcome.selected:
        sections.append(Section("选上了", tuple(outcome.selected), Tone.GOOD))
    if outcome.pending:
        sections.append(Section("还没选上", tuple(outcome.pending), Tone.WARN))
    if outcome.dropped:
        sections.append(
            Section(
                "停止尝试",
                tuple(f"{name}（{why}）" for name, why in outcome.dropped),
                Tone.INFO,
            )
        )
    if outcome.error:
        title, tone, body = "运行已停止", Tone.BAD, (outcome.error,)
    else:
        title = f"已停止：{outcome.reason}"
        tone = Tone.GOOD if outcome.selected else Tone.INFO
        body = ()
    return Mail(
        title,
        tone,
        body=body,
        facts=(
            ("选上", f"{len(outcome.selected)} 门"),
            ("用时", format_duration(outcome.elapsed)),
            ("请求", f"{outcome.requests} 个"),
        ),
        sections=tuple(sections),
        table=tuple(
            (name, str(requests), breakdown)
            for name, requests, breakdown in outcome.per_course
        ),
        label="结束汇总",
    )
