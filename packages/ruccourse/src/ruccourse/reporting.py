from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from rich.text import Text

from . import theme
from .frame import closing_panel, format_duration, timeline_line
from .ledger import ENOUGH_TO_JUDGE, Ledger
from .notify import Notifier
from .outcome import SERVER_ERROR_PREFIX, Outcome, Reply
from .player import Player
from .settings import CourseSettings
from .ui import RunDashboard

if TYPE_CHECKING:
    from .runner import RunOutcome

LOGGER = logging.getLogger("ruccourse")


def won_line(course: str) -> Text:
    """The one line a night is for."""
    return Text.assemble(
        (f"{theme.OK} ", theme.STYLE_OK),
        (course, theme.STYLE_COURSE),
        (" is yours. ", theme.STYLE_OK),
        (
            "A seat was won, and the course has left the list so a later run "
            "leaves it be.",
            theme.STYLE_DIM,
        ),
    )


class RunReporter:
    """Everything the run says about itself while it is happening.

    Kept apart from the sending because its whole job is restraint: a run goes
    quiet for minutes at a time and then sends hard for thirty seconds, and a
    reporter that says something on every tick buries the two or three lines
    that actually matter.
    """

    def __init__(
        self,
        *,
        settings: CourseSettings,
        ledger: Ledger,
        dashboard: RunDashboard,
        known_error_codes: set[str],
        player: Player,
        notifier: Notifier | None = None,
    ) -> None:
        self.settings = settings
        self.ledger = ledger
        self.dashboard = dashboard
        self.player = player
        self.notifier = notifier or Notifier()
        # Purely a dedupe for the "unknown errorCode" warning: the Outcome
        # itself is decided by read_reply, not by this set.
        self.warned_error_codes = set(known_error_codes)
        self._warned_this_round = False

    def start_round(self) -> None:
        self._warned_this_round = False

    def end_round(self) -> None:
        """Leave one line in scrollback per Round, so the morning terminal
        reads as a timeline. The log has the same facts, at INFO."""
        row = self.ledger.last_round()
        if row is None:
            return
        line = timeline_line(row)
        self.dashboard.say(line)
        if not self.dashboard.enabled:
            LOGGER.info(line.plain)

    def note(self, reply: Reply) -> None:
        """Say something the first time an outcome we do not recognise shows up."""
        if not reply.unproductive or reply.error_code in self.warned_error_codes:
            return
        # An undelivered request carries our own synthesised code and already
        # reads as "network: ..." in the table; warning about it as an
        # unrecognised server reply points the finger in the wrong direction.
        if reply.outcome in (Outcome.UNDELIVERED, Outcome.SESSION_LOST):
            return
        self.warned_error_codes.add(reply.error_code)
        if reply.error_code.startswith(SERVER_ERROR_PREFIX):
            LOGGER.warning(
                "The academic system refused the request with %s.", reply.status
            )
            return
        LOGGER.warning(
            "Unknown errorCode %r; counting it as unproductive. Full response: %s",
            reply.error_code,
            reply.response,
        )

    def announce(self, reply: Reply, *, removed: bool, won: bool) -> None:
        """Say what became of a course, once, when it is finished with.

        Several requests for one course are in flight at a time, so the same
        outcome arrives more than once; only the reply that actually took the
        course off the list says so -- except a win, which the ledger flags
        the first time it is heard of, whoever got here first.
        """
        if removed or won:
            LOGGER.info(reply.message)
        if won:
            self.dashboard.say(won_line(reply.course_name))
            self.player.play()
            self.notifier.send(f"Won {reply.course_name}")

    def alarm(self, message: str) -> None:
        """Something has gone wrong that needs a person.

        The chime, not just a log line: the whole point of an unattended run is
        that nobody is reading the terminal, and a run that has stopped winning
        is exactly as quiet as one that is working.
        """
        LOGGER.error(message)
        self.player.play()
        self.notifier.send(message)

    def report(self, course_count: int) -> None:
        reqs, true_reqs, unproductive_ratio, worst_reqs = self.ledger.rates()
        this_round = self.ledger.tally.current_round
        threshold = (
            self.settings.acceptance_warning_fraction
            * self.settings.requests_per_second
            / max(1, course_count)
        )
        # Only when requests are actually being turned away. In the first
        # seconds of a round the replies have not landed yet, so the accepted
        # rate always reads low -- warning on that alone cried wolf every round.
        # Once per round, too: the same line every two seconds is fifteen
        # copies of one fact.
        if (
            worst_reqs < threshold
            and this_round.unproductive
            and this_round.requests >= ENOUGH_TO_JUDGE
        ):
            self._warn_about_refusals(unproductive_ratio, true_reqs, worst_reqs)
        if not self.dashboard.enabled:
            LOGGER.info(
                "sent %.2f req/s, accepted %.2f req/s, %s total",
                reqs,
                true_reqs,
                self.ledger.total_requests,
            )

    def _warn_about_refusals(
        self,
        unproductive_ratio: float,
        true_reqs: float,
        worst_reqs: float,
    ) -> None:
        if self._warned_this_round:
            return
        self._warned_this_round = True
        this_round = self.ledger.tally.current_round
        undelivered = this_round.undelivered
        if undelivered * 2 >= this_round.unproductive:
            # Most of the failures never reached the academic system, so this is
            # a network problem here. Saying "rejected" would send the user
            # tuning requests_per_second, which is not what is wrong.
            LOGGER.warning(
                "%s of %s requests never reached the server; the connection is "
                "the limit, not the server. Accepted %.2f req/s.",
                undelivered,
                this_round.requests,
                true_reqs,
            )
            return
        LOGGER.warning(
            "%.1f%% of requests refused; accepted %.2f req/s, "
            "slowest course %.2f req/s",
            unproductive_ratio * 100,
            true_reqs,
            worst_reqs,
        )

    def summary(self, outcome: RunOutcome) -> None:
        # The run is over, and a chime still ringing over the summary is the
        # last thing anyone needs at three in the morning.
        self.player.stop()
        LOGGER.info(
            "Stopped after %s requests in %s",
            outcome.requests,
            format_duration(outcome.elapsed),
        )
        # What the academic system actually said, per course. Without it a run
        # reports only that nothing was won, and leaves the reader unable to
        # tell a full course from a refused one from a network that was never
        # carrying the requests at all -- three findings with three different
        # answers, and only one of them worth changing a setting over.
        for name, requests, breakdown in outcome.per_course:
            LOGGER.info("%s: %s requests -- %s", name, requests, breakdown)
        if outcome.selected:
            LOGGER.info("Selected: %s", ", ".join(outcome.selected))
        # Where in the Round each seat was won. Two real wins are the only
        # timing evidence this tool had ever left behind before this line.
        for line in outcome.wins:
            LOGGER.info(line)
        if outcome.pending:
            LOGGER.info("Still unselected: %s", ", ".join(outcome.pending))
        self.notifier.send(summary_text(outcome))
        # The run is over: nothing is left to stall, and the summary is the
        # one message worth waiting a few seconds for.
        self.notifier.wait()
        # The same facts, once more, as the thing a person actually reads:
        # the frame has just stopped moving, and this goes under it. Not
        # through `say`, which needs the frame to be live -- and by now it is
        # not, which is the point.
        self.dashboard.finish(closing_panel(outcome))


def summary_text(outcome: RunOutcome) -> str:
    """The closing panel's first lines, as a phone shows them."""
    parts = [
        f"Stopped: {outcome.reason} · {outcome.requests} requests in "
        f"{format_duration(outcome.elapsed)}"
    ]
    if outcome.selected:
        parts.append("Won " + ", ".join(outcome.selected))
    if outcome.pending:
        parts.append("Still wanted " + ", ".join(outcome.pending))
    return "\n".join(parts)
