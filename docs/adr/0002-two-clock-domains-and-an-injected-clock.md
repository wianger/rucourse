# Keep server time and local time as separate types, behind an injected clock

Every reading of time in a run — wall clock, monotonic, and waiting — goes
through a `Clock` handed in at construction, and `ServerClock` *holds* one
rather than *being* one. Two things fall out of that: a run can be driven by a
`FakeClock` that makes eight hours cost milliseconds, and the two clock domains
the timing model depends on cannot be confused for each other.

## Why the seam exists at all

The bugs this code has actually had are all timing bugs, and all of them only
appear hours in: an idle that overshot the start of a round by a third, a
session check that outlived the window it was protecting, requests that escaped
a window after it closed. None is reachable by a unit test of a single method,
and a test that patched `datetime.now()` inside a module would be coupled to the
very code it was meant to protect — a refactor could move the call and the test
would keep passing. So the clock is a collaborator, and the fake is an ordinary
implementation of it.

The cost is real and worth naming: `CourseRunner`, `RateLimiter`,
`RunDashboard`, `Interlude` and `Closure` all take a clock, and `RoundWindow` a
`ServerClock`, that they did not need before, and a module that reaches for `asyncio.sleep` directly will be
silently jumped over rather than waited for under simulation. That is the trade.

## Why `ServerClock` is not itself a `Clock`

The obvious design is a decorator: `ServerClock` wraps a `Clock`, shifts `now()`
by the measured offset, and callers hold a `Clock` without caring which one.
Rejected, because the two are not interchangeable and the whole point is that
they are not:

- **Server time** is where seats are released, so it aims the window and places
  every round mark (ADR-0001).
- **Local time** is this machine's, so it measures elapsed stretches, drives
  every wait, honours `--until`, and is what the dashboard displays.

`--until 08:00` means eight o'clock *here*, not eight o'clock on the academic
system's clock — those differ by the offset, and a run that stopped at the wrong
one would be a bug nobody would notice for a season. A decorator makes the two
substitutable at exactly the call sites where substituting them is the defect,
and the type checker would have nothing to say about it. Two types cost a little
verbosity at construction and make the mistake unspellable.

## Consequences worth knowing before you change it

`ServerClock.local_time()` exists so that the client can pair a raw local
reading with a `Date` header, and it returns wall-clock epoch seconds rather
than a monotonic value on purpose: it is being compared against the server's
wall clock. It belongs to the class whose whole job is that comparison. The
other crossings: the dashboard's next Mark, shown in local time by taking the
measured offset off the server-clock Mark; and the end of a `--from` hold, a
Local-clock deadline brought forward by however far the server runs ahead.

`FakeClock` advances only when every task in the run is parked on it. That
holds only while all waiting goes through the clock: an `asyncio.wait_for`
timeout is real time even when nothing else in the run is.
