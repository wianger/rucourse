from __future__ import annotations

import logging

from .outcome import SERVER_ERROR_PREFIX, Outcome, SelectionResult
from .pacing import RateController
from .player import Player
from .settings import CourseSettings
from .stats import RunStats
from .ui import RunDashboard, format_duration

LOGGER = logging.getLogger("ruccourse")

# Below this many replies in a round, a loss ratio is noise. One refusal in the
# first tick of a round is not "100% of requests refused", and saying so is how
# a warning teaches people to ignore warnings. The rate controller draws the
# same line for the same reason.
ENOUGH_TO_JUDGE = 5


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
        stats: RunStats,
        dashboard: RunDashboard,
        controller: RateController,
        known_error_codes: set[str],
        player: Player,
    ) -> None:
        self.settings = settings
        self.stats = stats
        self.dashboard = dashboard
        self.controller = controller
        self.player = player
        self.selected: list[str] = []
        """Course names won, in the order the news arrived."""
        # Purely a dedupe for the "unknown errorCode" warning: the Outcome
        # itself is decided by classify_result, not by this set.
        self.warned_error_codes = set(known_error_codes)
        self._warned_this_round = False

    def start_round(self) -> None:
        self._warned_this_round = False

    def note(self, result: SelectionResult) -> None:
        """Say something the first time an outcome we do not recognise shows up."""
        if not result.unproductive or result.error_code in self.warned_error_codes:
            return
        # An undelivered request carries our own synthesised code and already
        # reads as "network: ..." in the table; warning about it as an
        # unrecognised server reply points the finger in the wrong direction.
        if result.outcome in (Outcome.UNDELIVERED, Outcome.SESSION_LOST):
            return
        self.warned_error_codes.add(result.error_code)
        if result.error_code.startswith(SERVER_ERROR_PREFIX):
            LOGGER.warning(
                "The academic system refused the request with %s.", result.status
            )
            return
        LOGGER.warning(
            "Unknown errorCode %r; counting it as unproductive. Full response: %s",
            result.error_code,
            result.response,
        )

    def announce(self, result: SelectionResult, *, removed: bool) -> None:
        """Say what became of a course, once, when it is finished with.

        Several requests for one course are in flight at a time, so the same
        outcome arrives more than once; only the reply that actually took the
        course off the list says so.

        Except a win, which is announced whoever got here first. The academic
        system answers a second request with "already taken" once the first has
        committed, and that reply can overtake the success that caused it --
        which used to end the night with the won course reported as merely
        already taken, missing from both lists, and no chime.
        """
        won = result.selected and result.course_name not in self.selected
        if removed or won:
            LOGGER.info(result.message)
        if won:
            self.selected.append(result.course_name)
            self.player.play()

    def alarm(self, message: str) -> None:
        """Something has gone wrong that needs a person.

        The chime, not just a log line: the whole point of an unattended run is
        that nobody is reading the terminal, and a run that has stopped winning
        is exactly as quiet as one that is working.
        """
        LOGGER.error(message)
        self.player.play()

    def report(self, course_count: int) -> None:
        reqs, true_reqs, unproductive_ratio, worst_reqs = self.stats.rates()
        threshold = (
            self.settings.loss_warning_threshold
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
            and self.stats.current_round.unproductive
            and self.stats.current_round.requests >= ENOUGH_TO_JUDGE
        ):
            self._warn_about_losses(unproductive_ratio, true_reqs, worst_reqs)
        if not self.dashboard.enabled:
            LOGGER.info(
                "sent %.2f req/s, accepted %.2f req/s, %s total",
                reqs,
                true_reqs,
                self.stats.totals.total_requests,
            )
        self.controller.adjust(true_reqs, self.stats.current_round.requests)

    def _warn_about_losses(
        self,
        unproductive_ratio: float,
        true_reqs: float,
        worst_reqs: float,
    ) -> None:
        if self._warned_this_round:
            return
        self._warned_this_round = True
        undelivered = self.stats.current_round.undelivered
        if undelivered * 2 >= self.stats.current_round.unproductive:
            # Most of the losses never reached the academic system, so this is
            # a network problem here. Saying "rejected" would send the user
            # tuning requests_per_second, which is not what is wrong.
            LOGGER.warning(
                "%s of %s requests never reached the server; the connection is "
                "the limit, not the server. Accepted %.2f req/s.",
                undelivered,
                self.stats.current_round.requests,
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

    def summary(
        self,
        elapsed: float,
        pending: list[str],
        *,
        wins: list[str] | None = None,
    ) -> None:
        # The run is over, and a chime still ringing over the summary is the
        # last thing anyone needs at three in the morning.
        self.player.stop()
        selected = self.selected
        LOGGER.info(
            "Stopped after %s requests in %s",
            self.stats.totals.total_requests,
            format_duration(elapsed),
        )
        # What the academic system actually said, per course. Without it a run
        # reports only that nothing was won, and leaves the reader unable to
        # tell a full course from a refused one from a network that was never
        # carrying the requests at all -- three findings with three different
        # answers, and only one of them worth changing a setting over.
        for counter in self.stats.totals.course_totals.values():
            LOGGER.info(
                "%s: %s requests -- %s",
                counter.name,
                counter.total,
                counter.summarise(),
            )
        if selected:
            LOGGER.info("Selected: %s", ", ".join(selected))
        # Where in the Round each seat was won. Two real wins are the only
        # timing evidence this tool had ever left behind before this line.
        for line in wins or []:
            LOGGER.info(line)
        if pending:
            LOGGER.info("Still unselected: %s", ", ".join(pending))
