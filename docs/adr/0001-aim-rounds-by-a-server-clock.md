# Aim rounds by a server clock read from response Date headers

Seats are released on the academic system's clock, not on this machine's, and a
round is aimed at a particular second — the window opens fifteen seconds before
the mark and stays open for thirty-one. A local clock a second or two off aims
the whole window at the wrong moment, so `ServerClock` estimates the offset from
the `Date` header that every response already carries, and `RoundWindow` reads
the time through it.

## Considered options

**NTP, or trusting the system clock.** Rejected: it corrects the machine against
a time source, which is not the same as the *academic system's* clock. If
jw.ruc.edu.cn is itself a second off UTC, a perfectly synchronised local clock is
still a second off the thing that matters, and the whole timing model is
expressed relative to that server. Reading its own `Date` header measures exactly
the quantity we care about and costs nothing — the header is on every reply we
were making anyway.

**A dedicated time request.** Rejected: it spends a request, and the value goes
stale between rounds. Sampling continuously from the traffic we already send
keeps the estimate fresh for free.

## Consequences worth knowing before you change it

Two details in `clock.py` look like noise and are not, so please do not simplify
them without reading this:

- **`+ 0.5` on the parsed time.** HTTP `Date` is truncated to the second, so the
  real instant is uniformly distributed in `[Date, Date + 1)`. The midpoint is
  the unbiased estimate. Dropping it biases every round half a second early.
  Local time is taken as the midpoint of the round trip for the same reason.
- **`median`, not `mean`, over nine samples.** One request that queued behind a
  slow server produces a wildly wrong offset, and a mean carries that error into
  the aim of the next round. A median ignores it. This is the change most likely
  to be made in good faith by someone tidying up, and it would degrade every
  round's aim silently — nothing fails, the requests simply arrive at the wrong
  second and win nothing.

With no samples the offset is zero, so a run must get one before its first
round. It was once assumed that the session checks provided this — they do not:
`check_cookies_detailed` lives in `ruclogin` and never reaches this clock, so
nothing fed it until the first pool warm-up, at the *end* of the first wait.
The simulation caught it: with a server a few seconds ahead, the first round's
reserved tail and its warm-up both landed after the window had already opened.
A run therefore warms the pool once at startup, before anything is timed.

Which exposed the second half of it. The requests that *open* the pool pay for
DNS, TCP and TLS before they are sent, so the midpoint of their round trip sits
half a handshake — over a second, on a cold pool — after the moment the server
saw them. Feeding those to the clock biases the offset and aims every round of
the run early. So `warm_up` opens its connections untimed and then makes one
further request on an already-open connection, purely to read a `Date` worth
believing.
