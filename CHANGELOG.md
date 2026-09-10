# Changelog

Notable changes to `ruccourse` and `ruclogin`. Both packages share a version.

## Unreleased

### Fixed

- **A run could sit out every round and never send a request.** The idle
  countdown between rounds subtracted only the time spent sleeping, not the
  session check's round trip, so it overshot the start of the round by about a
  third, landed in a fresh wait, and repeated. Rounds are now counted down
  against a deadline.
- **A timed-out session check was treated as an expired session**, which opened
  a browser mid-run and stalled the round that was about to start. `ruclogin`
  now reports whether the server was reachable at all, and a check that never
  got an answer leaves the session alone. `ruccourse check` and `ruclogin check`
  say "could not reach the server" instead of sending you off to sign in again.
- **Draining in-flight requests before the idle was not charged to the wait**,
  so a slow request could again push the start of a round past its opening.
- **The last session check of a round could outlast the window it was meant to
  protect**; the tail of the idle now reserves the check's own timeout.
- **Requests could go out after the window closed**, when pacing or a busy
  concurrency slot carried them past it.
- `gen_semester_codes` stopped a year short, so courses for the coming academic
  year -- the ones selected over the summer -- were reported as "not a current
  semester code".
- The throughput warning fired at the start of every round, before any replies
  had landed, and blamed rejections that had not happened.
- Re-authenticating mid-run garbled the terminal: the sign-in prompt and the
  live table fought over it. The dashboard now steps aside.
- `collect` stored a course twice if it was clicked twice, spending double the
  request budget on it.
- Late replies for an already-selected course no longer pad the request rates.
- The round-robin between courses skipped one whenever another was removed.

### Added

- `ruccourse courses list/move/remove` -- inspect and reorder the captured list
  without editing JSON by hand. Order is the preference order.
- `priority_weight`: aim more of the request budget at the courses nearer the
  top of the list. Ordering is not cosmetic -- the category quota is shared, so
  winning a lower choice can spend the quota the top choice needed.
- `--until HH:MM` stops a run at a set time instead of running on.
- The connection pool is opened a few seconds before each round
  (`connection_warmup_seconds`). A cold pool cost a full DNS + TCP + TLS
  handshake -- measured at ~2.4s -- on the first requests of every round.
- Rounds are aligned to the server's clock, read from the `Date` header of every
  response, rather than to the local one.
- `round_lead_seconds` and `round_window_seconds` make the sending window
  explicit; it used to be an accident of two magic numbers.

### Changed

- **Every reading of time now goes through an injected clock.** Nothing in a
  run calls `datetime.now()`, `timeit.default_timer()` or `asyncio.sleep`
  itself, so a whole night of rounds can be driven by a fake clock in
  milliseconds instead of eight hours. The tests that used to reach into a
  module and replace its timer no longer do.
- **Server time and local time are separate types.** `ServerClock` holds a
  clock rather than being one: rounds are aimed on the academic system's clock,
  while waits, elapsed times, the stop time and everything on screen are on
  this machine's. They differ by the measured offset, and the two can no longer
  be swapped for one another by accident. See ADR-0002.
- Requires Python 3.12 or newer (was 3.14). Only two lines of syntax needed the
  newer version; 3.12 and 3.13 are now tested in CI.
- `request_timeout_seconds` 15 -> 10 and `max_request_retries` 2 -> 1: a request
  still waiting holds a concurrency slot, and the worst case used to be 45s.
- Connecting and reading have separate budgets (`connect_timeout_seconds`,
  `pool_timeout_seconds`). One number for all of them meant a 2-3s TLS
  handshake had to fit in the read timeout, and every slow handshake became a
  failed request reported as a server-side rejection.
- `silent` now defaults to false. The chime is the only thing that tells you a
  seat was won while you were doing something else.
- `gap` must divide 60, since rounds are placed by `minute % gap` and that
  resets on the hour.
- Transport logging (`httpx`) is quiet unless `--debug`; it was most of a long
  run's log file.
- `doctor` and `check` say which one is offline and which one asks the server.
