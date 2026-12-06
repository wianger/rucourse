# RUC Course Selection

Winning seats in Renmin University's academic system by replaying a captured
selection request during the moments when seats are released. `ruclogin`, a
repository of its own, acquires the session; this one spends it.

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
A Course's row in `courses.json`, in the order it was captured. What the list
shows and what tells two Courses of one name apart; requests are shared equally.
_Avoid_: priority, index, order

### Timing

**Round**:
One volley of selection requests, aimed at a single moment when seats are
released. Rounds repeat on a fixed interval.
_Avoid_: attempt, cycle, pass

**Round interval**:
How often a Round comes round, in minutes. Must divide 60, because Rounds are
placed by minute-of-hour.
_Avoid_: gap, period, frequency

**Seat release**:
The moment on the Server clock when seats appear in a Course: every five-minute
mark as far as is known, and only then. The Round interval follows it, and is a
setting so that it can follow a change too. A seat given up between marks is held until the next one,
so nothing is gained by asking between Rounds. What a Round is aimed at, and the
only thing that makes winning one possible.
_Avoid_: drop, opening, release time

**Phase**:
Where a run stands with respect to sending. Exactly one of: Interlude, Sending,
Finished.
_Avoid_: state, mode, stage, idle, closed (that word belongs to Closure)

**Window**:
The ten seconds around a Seat release when requests may be sent, opening three
seconds before the mark.
_Avoid_: slot, opening

**Interlude**:
The stretch between one Window and the next. The Session is re-checked inside
it, and that check cannot be interrupted once started, so it is timed to end
before the Window opens.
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

**Hard limit**:
The request rate nothing may exceed: ten a second, retries included.
Not a setting, because a cap that a config file can raise is not a cap.
_Avoid_: rate limit (that is the pacing), ceiling, max rate

### Outcomes

**Reply**:
What the academic system answered to one selection request — or, when nothing
came back, what stands in for an answer. Carries exactly one Outcome
and the system's own error code. A Round is made of Replies.
_Avoid_: result, response (that is the raw JSON inside a Reply), selection result

**Outcome**:
What a Reply says became of the request. Exactly one of: selected, no seats,
already taken, quota full, refused, undelivered, selection over, unrecognised,
session lost.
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
error. Not a lost Session, which the system signals
differently and which is a different Outcome.
_Avoid_: rejected, denied, error

**Selection over**:
The academic system says the selection period has ended (选课已结束). Nothing can
be won until the next one, so the run stops at once rather than waiting.
_Avoid_: closed (that word belongs to Closure), finished

**Closure**:
The academic system has gone away for the night: a whole Round answered with
nothing but "not found". A run in Closure waits rather than stops: one request
at each mark instead of a Round, back to Rounds as soon as one is answered, and
a fresh sign-in if that answer shows the session died overnight.
_Avoid_: outage, downtime, maintenance, offline

### Refusal

**Pre-flight**:
Everything that must be true before a night of requests is worth starting. What
it finds is either fatal — the night is already lost, so the run refuses — or
advisory, said once and stepped over. `doctor` runs it without starting.
_Avoid_: validation, health check

### Session

**Session**:
The authenticated cookies that let a selection request be made. Acquired by
signing in through the real single sign-on page, then reused until it expires.
_Avoid_: login, credentials, auth

**Session loss**:
A Session that has expired. Known for certain from a selection request the
system answers with "unauthorised" or by sending it back to the sign-on page;
suspected from a check between Rounds. Answered by signing in again at once,
without a person, because every request until then is wasted. A sign-in that
merely did not finish is tried again after the next Round, until the Stop time;
the run ends only when no sign-in can succeed without a person: no saved
password, a wrong one, or a locked account.
_Avoid_: logout, timeout, auth failure

**Semester code**:
The academic system's identifier for a term, such as `2023-2024-1`. Every Course
in a list must share one.
_Avoid_: term id, year code
