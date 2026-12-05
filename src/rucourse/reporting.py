from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from rich.text import Text

from . import theme
from .frame import closing_panel, format_duration
from .ledger import Ledger
from .notify import Notifier
from .outcome import REJECT_ERROR_CODES, Outcome, Reply
from .player import Player
from .ui import RunDashboard

if TYPE_CHECKING:
    from .runner import RunOutcome

LOGGER = logging.getLogger("rucourse")


class RunReporter:
    """Everything the run says about itself: to the log, the screen, the room
    and the phone."""

    def __init__(
        self,
        *,
        ledger: Ledger,
        dashboard: RunDashboard,
        player: Player,
        notifier: Notifier | None = None,
    ) -> None:
        self.ledger = ledger
        self.dashboard = dashboard
        self.player = player
        self.notifier = notifier or Notifier()
        self._known_codes = set(REJECT_ERROR_CODES)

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
            self.player.play()
            self.notifier.send(f"选上了 {reply.course_name}")

    def alarm(self, message: str) -> None:
        """Something has gone wrong that needs a person, and nobody is watching."""
        LOGGER.error(message)
        self.player.play()
        self.notifier.send(message)

    def summary(self, outcome: RunOutcome) -> None:
        self.player.stop()
        text = summary_text(outcome)
        LOGGER.info(text)
        for name, requests, breakdown in outcome.per_course:
            LOGGER.info("%s：%s 个请求，%s", name, requests, breakdown)
        self.notifier.send(text)
        # The run is over: nothing is left to stall, and the summary is the
        # one message worth waiting a few seconds for.
        self.notifier.wait()
        self.dashboard.console.print(closing_panel(outcome))


def summary_text(outcome: RunOutcome) -> str:
    """The closing panel's first lines, as a phone shows them."""
    parts = [
        f"已停止：{outcome.reason} · {format_duration(outcome.elapsed)} 内发出 "
        f"{outcome.requests} 个请求"
    ]
    if outcome.selected:
        parts.append("选上了 " + "、".join(outcome.selected))
    if outcome.pending:
        parts.append("还没选上 " + "、".join(outcome.pending))
    return "\n".join(parts)
