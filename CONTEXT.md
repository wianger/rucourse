# RUC Course Selection

Winning seats in Renmin University's academic system by replaying a captured
selection request during the moments when seats are released. One context
covering both packages: `ruclogin` acquires the session, `ruccourse` spends it.

## Language

### The target

**Course**:
One thing a seat is wanted in. Carries a name, a semester code, a preference
position, and the captured request body that asks for it.
_Avoid_: payload (that is one field of a Course, not the Course), target, entry

**Payload**:
The captured HTTP request body for one Course, stored verbatim and never
interpreted beyond the two fields the glossary names.
_Avoid_: body, request, course data

**Preference position**:
A Course's rank in `courses.json`, first being most wanted. Determines its share
of requests, because the category quota is shared and winning a lower choice can
spend the quota the top choice needed.
_Avoid_: priority, index, order

### Timing

**Round**:
One burst of selection requests, aimed at a single moment when seats are
released. Rounds repeat on a fixed interval.
_Avoid_: attempt, cycle, pass

**Round interval**:
How often a Round comes round, in minutes. Must divide 60, because Rounds are
placed by minute-of-hour.
_Avoid_: gap, period, frequency

**Seat release**:
The moment on the Server clock when seats appear in a Course: every five-minute
mark, and only then. A seat given up between marks is held until the next one,
so nothing is gained by asking between Rounds. What a Round is aimed at, and the
only thing that makes winning one possible.
_Avoid_: drop, opening, release time

**Phase**:
Where a run stands with respect to sending, the one question a Round asks.
Exactly one of: Interlude, Shoulder, Peak, Closure, Finished — with a Burst
being a Shoulder aimed at nothing. What the screen names first, because it is
the answer to "what is it doing right now?"
_Avoid_: state, mode, stage, idle, closed (that word belongs to Closure)

**Window**:
The stretch of time within a Round when requests may be sent. It opens a lead
before the interval mark and stays open for a fixed duration.
_Avoid_: slot, opening

**Peak**:
The few seconds of a Window centred on the Seat release, when requests go out
as fast as the Hard limit allows and as many as that needs in flight. The part
of a Round that can win; everything else is there to serve it.
_Avoid_: burst (that is a startup check), spike, surge

**Shoulder**:
The rest of a Window on either side of the Peak, paced at the ordinary rate.
Cheap presence: it samples the Server clock and catches a release that lands a
little off the mark, but is not where seats are won.
_Avoid_: tail, margin, padding

**Interlude**:
The stretch between one Window and the next. Two jobs have to finish inside it
— the Session is re-checked and the connection pool is warmed — and neither can
be interrupted once started, so both are timed to end before the Window opens.
_Avoid_: idle, gap, downtime, between rounds

**Server clock**:
The academic system's clock, estimated from response `Date` headers. Seats are
released on it, not on this machine's, so every Round is aimed by it.
_Avoid_: time offset, drift, skew

**Local clock**:
This machine's clock. It measures how long something took, drives every wait,
and is what the screen shows. Never used to aim a Round: that is the Server
clock's job, and the two differ by however far apart they are.
_Avoid_: system clock, real time, wall clock

**Stop time**:
When a run must stop, whatever is still pending. Given on the Local clock,
because it is the user's evening that is ending, not the academic system's.
_Avoid_: deadline, until, end time

**Start time**:
The earliest Seat release a run may aim at: the first Round is aimed at the
first mark at or after it, and its Window opens the usual lead before that
mark. Until then the run holds — one long Interlude, on the Local clock like
the Stop time, because it is the user's morning. Not a Stop time in reverse:
a Stop time cuts a Window short, a Start time never moves one.
_Avoid_: delay, schedule, wait until, begin

**Burst**:
Sending live selection requests immediately at startup, ignoring the Window, to
prove the pipeline works before the Round that matters. Real requests against a
real account, not a rehearsal.
_Avoid_: warmup, test, dry run

**Hard limit**:
The request rate no setting may exceed: ten a second. Inherited from the
ancestor project, which capped its speed so that the tool could not be made
abusive without editing its source. The Peak runs at it; nothing runs above
it; and it is not a setting, because a cap that a config file can raise is
not a cap.
_Avoid_: rate limit (that is the pacing), ceiling, max rate

**Warm-up**:
Opening pooled connections ahead of a Window so the first requests of a Round do
not pay for DNS, TCP and TLS. Concerns connections only, never scheduling.
_Avoid_: preheat, priming

**Tally**:
The running count of Replies by Outcome, for the Round in progress and for
the run so far. What the screen shows while a run is on; lives only as long
as the run, unlike the Round record, which outlives it.
_Avoid_: stats, counters, totals

**Round record**:
The account of one Round that outlives the run: how many requests were sent,
what each reply was, how long replies took, how far the Server clock stood from
the Local clock, and at what second past the mark every reply other than "no
seats" landed. The only evidence a Round leaves behind; tuning reads it, a
rehearsal writes it too.
_Avoid_: stats, metrics, telemetry, log

### Outcomes

**Reply**:
What the academic system answered to one selection request — or, when nothing
came back, what stands in for an answer. Carries exactly one Outcome, the
system's own error code, and how long it took. A Round is made of Replies;
the Round record keeps one line for each.
_Avoid_: result, response (that is the raw JSON inside a Reply), selection result

**Outcome**:
What a Reply says became of the request. Exactly one of: selected, no seats,
already taken, quota full, refused, undelivered, unrecognised, session lost.
_Avoid_: result status, error code, classification

**Selected**:
A seat was won. The domain's own word (选课); the only Outcome that is a success.
_Avoid_: acquired, booked, got

**Resolved**:
A Course needs no more requests, whether or not it was Selected — a seat was won,
it was already taken, or its category quota is spent.
_Avoid_: terminal, done, finished, complete

**Undelivered**:
The request never reached the academic system. Distinct from refused, because
blaming the university for a local network fault sends the user tuning the wrong
setting.
_Avoid_: transport error, failed, rejected

**Refused**:
The academic system received the request and declined it — server busy, HTTP
error, selection closed. Not a lost Session, which the system signals
differently and which is a different Outcome.
_Avoid_: rejected, denied, error

**Closure**:
The academic system has gone away for the night: a whole Round answered with
nothing but "not found". Seats will be released again when it reopens, at a
known hour, so a run in Closure waits rather than stops — probing now and then
in case the night was shorter than usual, and signing in afresh before the
first Round of the morning.
_Avoid_: outage, downtime, maintenance, offline

### Rehearsal and refusal

**Pre-flight**:
Everything that must be true before a night of requests is worth starting. What
it finds is either fatal — the night is already lost, so the run refuses — or
advisory, said once and stepped over. `doctor` is the command that runs the
offline half of it, in the CLI idiom; the check itself is the Pre-flight.
_Avoid_: validation, health check

**Simulated run**:
A whole night of Rounds against a stand-in for the academic system, finished in
seconds. Sends nothing, spends nothing, and never writes to the real course
list. Not a Burst, which is real requests against a real account.
_Avoid_: dry run, test run, mock

### Session

**Session**:
The authenticated cookies that let a selection request be made. Acquired by
signing in through the real single sign-on page, then reused until it expires.
_Avoid_: login, credentials, auth

**Session loss**:
A Session that has expired. Known for certain from a selection request the
system answers with "unauthorised" or by sending it back to the sign-on page;
suspected from a check between Rounds. Answered by signing in again at once,
without a person, because every request until then is wasted; a run that
cannot sign itself back in ends rather than going quiet.
_Avoid_: logout, timeout, auth failure

**Semester code**:
The academic system's identifier for a term, such as `2023-2024-1`. Every Course
in a list must share one.
_Avoid_: term id, year code
