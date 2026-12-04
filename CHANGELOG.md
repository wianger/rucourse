# Changelog

Notable changes to `rucourse` and `ruclogin`. Both packages share a version.

## Unreleased

### Removed

- **Requests go out only in the six seconds that can win a seat.** Gone with the
  rest of the window: `--burst`, `--simulate`, `tune`, the round records,
  `preference_weight`, the forty-connection warm-up and seventeen settings. The
  simulator lives on in the tests.

- **The full-screen app is gone; the command line is the whole tool.**
  `ruccourse` on its own now prints its help. `textual` is no longer a
  dependency, and `selected.json`, which only the sidebar read, is no longer
  written.

- **Dynamic pacing is gone, and the hard limit is no longer a setting.**
  `enabled_dynamic_requests` nudged the Shoulder rate toward the accepted
  rate; it was off by default, never turned on in any recorded run, and the
  Peak answers the question it was asked. `request_speed_hard_limit` was
  the cap the ancestor project put in so the tool could not be made abusive
  without editing its source -- and a config key is no such cap. It is now
  a constant, 10 requests per second; a `config.toml` naming either key is
  refused by name, as any unknown key is.

### Changed

- **`ruclogin` is a repository of its own**, wianger/ruclogin, for other tools to
  use; this one is a single package again.
- **Rounds last ten seconds**, from three before the mark, at six requests a
  second by default. No connections are opened ahead of them: it takes 20ms.

- **Dependencies are upgraded**; `pillow`, `cryptography` and `certifi` had known
  vulnerabilities. Run `uv run playwright install chromium` again afterwards.

- **`ruccourse` is now `rucourse`**, like the repository: the command, the
  package, the per-user directories and the `RUCOURSE_*` variables. Entries
  below this one use the old name.

- **`ruccourse collect` adds to the list instead of replacing it.** Adding a
  fourth course meant clicking the first three again, each click a real
  selection request. A course already on file is now reported as already
  captured and left where it is; new ones go in after. A capture for another
  semester still replaces the list -- the saved one is for a term that is
  over -- and `--replace` does so on demand.

- **`ruccourse courses` and `ruccourse config` list on their own.** The
  README promised the first and the app did both; on the command line each
  answered with a usage error. `--json` works on the bare forms too.

- **Two config keys renamed to the words the glossary uses.** `priority_weight`
  is `preference_weight` (a Course has a preference position, not a
  priority) and `loss_warning_threshold` is `acceptance_warning_fraction`
  (a loss, in this tool, is a lost Session; the warning is about requests
  refused). No migration: a `config.toml` naming the old key is refused by
  name, as any unknown key is.

- **The state files are replaced whole, never rewritten in place.** The
  course list is rewritten the moment a seat is won, at whatever hour that
  is, and a crash between truncating `courses.json` and finishing the write
  left an empty list for the next run to refuse. `courses.json`,
  `selected.json`, `headers.json` and `config.toml` now go to a sibling file
  first and are renamed over the original, which the filesystem does whole
  or not at all.

- **`config set` reads a value as the type the setting has, or says why
  not.** A bool read anything unfamiliar as false, so `config silent maybe`
  muted the chime without a word; a number that was not one answered with
  Python's `invalid literal`, and a value the settings refuse -- an interval
  that does not divide 60 -- with pydantic's whole report. Each is now one
  line naming the key, and nothing is written.

- **`--until` refuses a date that is already past.** A run that stops the
  moment it starts is a mistyped date, not a wish; the bare `HH:MM` form
  still rolls to the coming one. The app also skips the automatic sign-in
  when the session merely could not be checked -- a browser opened on a
  network that is down is a second failure in place of the one the
  pre-flight is about to explain.

- **`tune` gives one `peak_seconds` command, not two, and none that would
  change nothing.** Late seats and slow replies each asked for a longer
  Peak with their own figure; the reader was left to choose. A refusal rate
  at the floor rate names the finding without a command.

- **A broken `courses.json` is reported as broken.** The pre-flight read it
  as "No captured courses"; it now says which file and that re-capturing
  replaces it. A `selected.json` that cannot be read -- it is read on the
  way to announcing a seat won -- is a warning, never a lost announcement.

- **Signing in no longer opens a window unless it has to.** With credentials
  stored, the automatic attempt -- captcha and all -- runs in a headless
  browser first; a window opens only when that does not get there and
  somebody is there to finish in it. Mid-run, where nobody is, there is no
  window at all, where before one popped up over the dashboard.

### Fixed

- **`config` never prints the mail password**, and the log directories, where
  `--trace` saves, are owner-only.

- **A notification's key never reaches the log**, not even with `--debug`.

- **The mail server's certificate is checked** before the password is sent.

- **A slow server no longer delays the Peak.** With every slot waiting on a
  reply, its first request went out only when one came back.

- **The pre-flight refuses a list for another semester.** It accepted anything
  from the last three years. Semester 1 is also labelled autumn now, not spring.

- **One sign-in after a Closure, not two.** The second one ran across the first
  Peak of the morning.

- **A win is announced before the course list is saved.** A full disk used to
  swallow the news and leave the run asking for the seat all night.

- **A seat won is announced even when the reply that said so was lost.** The
  retry hears "already taken", which read as a course that was ours all along:
  no chime, no notification, and the course stayed on the list.

- **A run never ends in silence.** A network failure during a mid-run sign-in
  stopped the run without a chime or a notification. It now counts as a
  sign-in that did not finish, and any other error sounds the alarm too.
- **Retries and warm-ups obey the hard limit.** The warm-up opened sixty
  connections at once, and a server answering 503 was asked twice per launch:
  22 requests in a second. Every request now passes one limiter, and an
  answer from the server, however unwelcome, is not retried.

- **`ruccourse collect` opens the course list itself, and actually opens
  it.** The function that opened the selection page by its route had tests
  and no caller: `collect` went to the index every time. It is now called --
  and when a previous capture exists it goes one page further, to the course
  list, addressed by the semester and the two ids of the selection period
  that every captured payload carries. A first collect, which has no
  payload, still opens the selection centre; ids from a period the system
  no longer has fall back the same way.

- **A lost session is learned from the round, not from a check.** An HTTP
  401 on a selection request was classified as *refused* -- "the university
  declined" -- so a dead session inside a window read as a busy server, and
  the 401s in the log of 8 September were recorded that way. It is now its
  own outcome, *session lost*, proven by a 401 or a redirect to the sign-on;
  the round stops on the first one and the run signs in again at once, with
  nobody at the keyboard, and carries on with what is left of the window.
  Between rounds the every-ten-seconds check -- 322 "did not complete"
  warnings across twenty real runs, one line in seven of the whole log,
  some of them racing the window they were meant to protect -- becomes one
  check, at the start of the wait, with thirty seconds to answer, and none
  when a sign-in could not fit anyway. `cookies_check_interval_seconds` is
  gone and `cookies_check_timeout_seconds` is now
  `session_check_timeout_seconds`; a config file naming the old keys is
  refused, as any unknown key is. See ADR-0005 and #8.

### Added

- **`notify_url`: a seat won, a run that gave up, and the summary reach a
  phone.** The chime was the only signal, and it reaches the room the
  laptop is in; the point of a run is that nobody is in it. One setting:
  with `{text}` in the URL the message is put there and the URL fetched
  (Bark, ServerChan), without it the message is the body of a POST (ntfy,
  a webhook). Three messages a night at most, from a thread of their own so
  a slow one cannot stall a Round; a failure is one warning, never a stop.
  Course names, times and counts only -- nothing from a payload, cookie or
  token. `doctor` shows the host, never the key. A rehearsal sends none.
  `notify_email` sends the same three by mail, from an SMTP account given
  by `smtp_host`, `smtp_port`, `smtp_user` and `smtp_password` -- for QQ
  Mail and 163 the authorisation code, not the account password -- and
  `config` shows the password masked. Half a mail setup is a `doctor`
  warning naming the missing key, and sends nothing.

- **A rehearsal leaves its Round record behind, and `tune` can read it.**
  A Simulated run wrote its record into a scratch directory that was gone
  by the time the panel was read, so the quick start's loop -- `run
  --simulate`, then `tune` -- did not close until a real night had been
  spent. The record now goes under `records/rehearsals`, beside the real
  ones and never among them; `tune` reads rehearsals only while there is
  no real Round on record, and says so at the top when it does. The
  closing panel names the file for a rehearsal as it does for a run.

- **`run --from HH:MM`: a Start time, to match `--until`.** The night that
  matters most is selection opening, and the only ways to be there were to
  sit at the keyboard until 08:59 or to start early and spend requests on a
  closed system. The run now holds -- one long Interlude, on the Local
  clock -- and aims its first Round at the first mark at or after the Start
  time, warming the pool and opening the Window the usual lead before it.
  The pre-flight still runs at startup, so a dead session is found before
  the hold rather than after it. `--from` after `--until` is refused, as is
  `--burst` alongside it. The app takes the same flag on `run` and
  `simulate`.

- **A Chinese README.** The audience is RUC students, and the ancestor's
  most-read paragraph was its warning that the registrar has penalised users
  of scripts like this. `README.zh-CN.md` sits beside `README.md`, each
  linking to the other at the top, with that warning first in both. The
  full configuration table lives in the English one; the Chinese one lists
  the keys people actually change and links across. See #12.
- **One word to remember: `ruccourse login` and `ruccourse setup`.** A first
  run was `ruclogin login` → `ruccourse collect` → `ruccourse run
  --simulate` → `ruccourse run`, two commands from two packages before
  anything happened. `ruccourse login` is `ruclogin login` aimed at
  `ruccourse`'s own state directory (so `--config-dir` means the same thing
  to both), and `ruccourse setup` chains login → collect → doctor, stops at
  the first step that fails, and ends by saying what to run next. `ruclogin`'s
  own CLI is unchanged for anyone who installs it alone. See #11.
- **A window has a peak.** Seats are released on the five-minute mark and
  only then -- both real wins landed within seconds of one -- but a window
  was sent flat: 2 req/s over 31 seconds, about two requests in the second
  that mattered, and `max_concurrent_requests=8` over a 3.6s reply capped
  the whole client at ~2.2 req/s whatever the rate said. For `peak_seconds`
  (6) around the mark, starting two seconds before it, requests now go out
  at `peak_requests_per_second` (10, the hard limit) with an in-flight cap
  of rate × length; the shoulders keep the old rate and cap. Dynamic pacing
  steers the shoulders only; `--burst` has no peak. The pool is warmed to
  the peak's size -- sixty connections with the defaults, against eight
  before, and how long that takes on the real system is not yet measured;
  the round record's `peak_sent` and `peak_inflight` will say. A round now
  sends about 110 requests where it sent 62. The simulator releases its
  seat on the mark, so a rehearsal shows the peak winning. See #10.
- **A run waits out the night when the academic system closes.** Some
  nights around 23:00 every request starts coming back HTTP 404, until
  06:00; the run reported "100% rejected" and kept aiming rounds at it, or
  was stopped by hand and lost the morning. A round that comes back all
  "not found" now puts the run into *closure*: no rounds, one probe every
  fifteen minutes, and rounds resume at `reopens_at` (new setting, default
  `06:00`, server clock) or at the first probe that is answered. The
  dashboard says "Closed until 06:00", the round record notes the entry
  and exit, and `--until` still ends the run on time. See #9.
- **Every run leaves a round record.** Twenty real runs had produced a log
  that was half "Idle for 268s" and said nothing about any round: not how
  many requests it sent, not how long replies took, not the second past the
  mark at which a seat appeared -- so the two seats ever won were the whole
  of the tool's timing evidence about itself. A run now writes one JSONL file
  (see `ruccourse paths`) with a line per round and a line for every reply
  other than "no seats", placed in seconds from the mark, and the summary
  quotes it: `Won X at +3.2s from the 13:00 mark (Round 14 of 27, 71
  requests, offset -1.4s)`. A rehearsal writes the same file. Nothing from a
  payload, cookie or token is in it. See #7.

- **`ruccourse collect` opens the selection page directly.** The academic
  system is a single-page application and the selection page is one of its
  routes -- `student-choice-center`, resource code XSMH0303, the same code the
  selection request carries -- so it can simply be opened. The original tool
  clicks through the menu to reach it, which is the right path only on the menu
  it was written against. If the route will not open, the browser is left on
  the index rather than somewhere you did not ask to be.

### Fixed

- **An expired session found late in a wait no longer ends the run.** There is
  no room to sign in with seconds left before a window, but a wait always
  begins with room -- so it now waits for the next one instead of stopping,
  which cost the whole night to save one round. A run that could never fit a
  sign-in still gives up rather than going quiet.

## 1.0.0a2 - 2026-09-11

Signing in no longer needs a person, and a run now says what it was told.
Exercised against the real academic system for the first time: a burst of
forty requests, and an automatic sign-in through the captcha.

### Fixed

- **A session that expires mid-run is now renewed without stopping the run.**
  Automatic sign-in made that possible, but the budget did not: a mid-run
  sign-in was allowed only if `login_timeout_seconds` (300s) fitted before the
  window, and the wait between five-minute rounds never is -- so a run would
  refuse to try and stop, where signing itself in would have taken twenty
  seconds. The budget is now the cost of the automatic attempt, and a mid-run
  sign-in never waits for a person: nobody is there, and the five minutes it
  would spend looking is the round that mattered.
- **Actionable failures no longer print a traceback.** `entry_point` raised a
  `typer.Exit` from outside Click's runtime, which is the only thing that turns
  one into an exit code -- so it escaped as an exception and printed the
  traceback the function exists to prevent. Both CLIs were affected, and every
  actionable error surfaced that way.
- **A missing keyring no longer takes the sign-in down with it.** There is none
  on WSL or on a bare server, and storing the password failed, threw away the
  one just typed, and aborted `ruclogin login` -- with the browser that would
  have worked sitting right behind the prompt. It now offers the config file
  (mode 600, and says what that means) and carries on to the browser either
  way.
- **Every prompt now says why it cannot ask, instead of aborting in one word.**
  `ruclogin credentials` takes `RUCLOGIN_USERNAME`/`RUCLOGIN_PASSWORD` when
  there is no terminal to type at, and `ruccourse run` says to pass `--yes`
  rather than dying on a confirmation nobody could answer.
- **An expired session no longer ends the night in silence.** The single
  sign-on always wants a person, so a mid-run sign-in cannot succeed with
  nobody at the keyboard -- and the old behaviour was to log the failure and
  retry every ten seconds until morning. Measured on a simulated two-hour
  night whose session died halfway: eighteen of the eighteen remaining rounds
  sent nothing, across eighteen sign-in attempts totalling ninety minutes,
  while the run looked perfectly healthy. It now stops, sounds the chime and
  says to sign in again. A run that cannot win anything is worth less than one
  that says so.
- **A sign-in is never started when it cannot finish before the window opens.**
  The wait between rounds reserved twenty seconds for a session check; a
  sign-in blocks for five minutes, longer than a whole round, and used to run
  straight through the window it was meant to protect.

### Added

- **Signing in no longer needs a person.** `ruclogin` reads the sign-on captcha
  with `ddddocr` and submits the form itself, falling back to the browser when
  it cannot -- which is what the original tool this replaces has always done,
  and what the rewrite had dropped. Without it a run is bounded by the life of
  a session, measured at well under two hours. See ADR-0004.
- **`ruclogin login` asks for credentials the first time**, since that is the
  moment you are already thinking about signing in, and a first run should not
  be a scavenger hunt for a second command. Press Enter to skip and use the
  browser as before.
- **`ruclogin credentials`** changes them later, or sets them without signing
  in. The password goes to the system keyring, and only reaches the config
  file if you pass `--allow-plaintext-password`. Nothing reached
  `update_username_and_password` before this: the function existed with no way
  to call it.
- **A run now says what the academic system actually told it**, per course, at
  the end: `强化学习01班: 40 requests -- 38 no seats, 1 refused, 1 undelivered`.
  "Still unselected" alone could not distinguish a full course from a refused
  one from a network that was never carrying the requests -- three findings
  with three different answers, and only one of them worth changing a setting
  over. `--simulate` prints the same breakdown, so a rehearsal reads the way
  the morning will.

## 1.0.0a1 - 2026-09-10

The first release from the rewrite. Everything below is against the original
`panjd123/RUC-CourseSelectionTool`, which this replaces.

### Fixed

- **`ruccourse collect` could not be finished without a terminal.** It waited
  on `input()` for "Press Enter when you are done", which reaches EOF the
  instant it is called when stdin is not interactive -- closing the browser
  before a single course could be clicked and reporting it only as "Aborted."
  With no terminal attached it now waits for the browser window to be closed
  instead, and says so.
- **The pool was warmed even when the wait was too short to fit a warm-up**,
  which could not finish before the window opened and so spent the first
  seconds of the round on a handshake the pool did not need.
- A rehearsal no longer warns that headers are missing when they are not: the
  simulation's scratch directory is given the real ones.
- **A stale course list is now refused rather than warned about.** It passes
  every other check -- the session is good, the payloads are complete -- and is
  then refused every request until morning. `--force` covers the other
  direction, where the calendar is wrong about the term rather than the user.
- **"100% of requests refused" no longer fires on a round's first reply.** One
  refusal is not a loss rate; saying so is how a warning teaches people to
  ignore warnings.
- **A run's first round was aimed by the local clock, not the server's.**
  Nothing fed the server clock until the first pool warm-up, which happens at
  the *end* of the first wait -- so with a server a few seconds off, the first
  round's session check and its warm-up both ran past the moment the window
  opened. The pool is now warmed once at startup, before anything is timed.
- **Warming the pool biased the clock and aimed every round early.** The
  requests that open connections pay for DNS, TCP and TLS before they are sent,
  putting the midpoint of their round trip over a second after the moment the
  server saw them. Those are no longer timed; one further request on an
  already-open connection provides the sample instead.
- **A won seat could go unannounced.** The academic system answers a second
  request with "already taken" once the first has committed, and that reply can
  overtake the success that caused it. The course was then reported as merely
  already taken, appeared in neither the selected nor the pending list at the
  end of the run, and no chime played.
- **The academic system's own refusals were reported as unrecognised replies.**
  "Server busy", "preparing data" and "selection closed" now read as refusals,
  which is what they are, instead of inviting the reader to go looking for a
  reply we had failed to understand.
- **The wait between rounds could not correct itself.** Its deadline was fixed
  as a local instant at the moment the server's clock was least well known; it
  is now held on the server's clock, so every reply that lands during the wait
  sharpens the aim.
- **The pool was warmed for rounds the stop time would never allow**, pushing
  the stop past the second it was asked for.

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

- **`ruccourse run --simulate`** — a whole night of rounds against a stand-in
  for the academic system, in a few seconds. Uses your captured course list
  when there is one and a demonstration pair when there is not, so it answers
  both "did this install?" and "would tonight have worked?". Sends nothing,
  and runs against a throwaway state directory: a rehearsal never touches the
  real `courses.json`. See ADR-0003.
- **One pre-flight behind `doctor`, `check` and the start of `run`.** `run`
  performs it every time and refuses a setup that would waste the night;
  `--force` overrides. Three code paths that each decided for themselves
  whether a setup was sound had already disagreed once -- the semester check
  lived in one of them and not the other.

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
- **The between-rounds work is its own thing now, called an Interlude.**
  `RoundWindow` is left with the window geometry and nothing else -- every
  question it answers is a pure function of the settings and the time -- while
  the countdown, the session check and the pool warm-up moved out. The two had
  been sharing a file: a geometry that has never been wrong, and a countdown
  that has been wrong four times.
- The runner no longer owns the chime or the list of what was won. Announcing a
  result is the reporter's job, which is what everything else it does is too.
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
