# RUC Course Selection Tool

**English** · [中文](README.zh-CN.md)

> ⚠️ For study and reference only. Students have been penalised for using automated
> course selection tools. If you do not understand what this script does or cannot
> assess the risk yourself, do not use it. You assume all risk.

A `uv` workspace with two packages. This is a rewrite of
[panjd123/RUC-CourseSelectionTool](https://github.com/panjd123/RUC-CourseSelectionTool),
maintained at [github.com/wianger/rucourse](https://github.com/wianger/rucourse).

It contains two packages:

- **`ruclogin`** — opens the real single sign-on page with Playwright and saves the
  authenticated session.
- **`ruccourse`** — replays the captured selection request over async HTTP using
  that saved session.

## Install uv

Linux is the platform this is developed and tested on. The code has branches
for macOS and Windows, and `uv` installs on both, but nothing here has been run
there; treat those as untested.

Everything below is driven by [uv](https://docs.astral.sh/uv/), which manages the
Python interpreter, the virtualenv and the lockfile. Install it once:

```bash
# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh

# Windows (PowerShell)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

It is also on Homebrew (`brew install uv`), Scoop (`scoop install uv`), WinGet
(`winget install --id=astral-sh.uv -e`) and pipx (`pipx install uv`). Restart the
shell afterwards so `uv` is on `PATH`, and check it:

```bash
uv --version
```

You do **not** need to install Python yourself. This project requires Python 3.12 or newer,
and `uv sync` fetches a matching interpreter automatically if the system does not
have one.

## Quick start

```bash
git clone https://github.com/wianger/rucourse.git
cd rucourse

uv sync --all-packages
uv run playwright install chromium

uv run ruccourse setup            # sign in, click each course you want, check the setup
uv run ruccourse run --simulate   # rehearse a night in a few seconds
uv run ruccourse run
uv run ruccourse tune             # the morning after: what the records say
```

`uv run ruccourse` on its own opens the app. The subcommands below stay for
scripting; the app is the front door for a person.

## The app

One screen, the way Claude Code works: a transcript, a prompt under it, and a
sidebar of your courses -- `◌` before one still wanted, `✔` before one whose
seat is won.

```
> run
No working session, so first:
? Student number
> 2023000000
? Password
> ••••••••
⏺ Signed in — …
⏺ Pre-flight passed
? I understand the risk. Continue? (Y/n)
>
```

- **`run`** does the whole evening: signs in if there is no working session,
  opens the browser to capture courses if there are none, then runs. The
  live frame stays at the bottom of the transcript; a status bar above the
  prompt says the Phase and when the next release is.
- **Every command below** works here without `uv run ruccourse` in front:
  `doctor`, `login`, `collect`, `simulate`, `run --until 08:00`,
  `courses move 2 1`, `config requests_per_second 3`, `tune`.
- **`/`** opens the menu; keep typing to filter, Tab or Enter to complete a
  command and then its arguments (`/config ` lists the settings with their
  values, `/courses remove ` the courses by position).
- **↑ ↓** recall earlier lines, across restarts. **Esc** stops what is running,
  **ctrl+u** clears the line, **ctrl+l** the transcript, **ctrl+c** leaves.
- Reading commands (`courses`, `config`, `doctor`, `tune`, `help`) work while a
  run is on; a second run, or a browser, waits for it to stop.
- The app draws in your terminal's own colours, so a transparent or themed
  terminal shows through.

## Commands

```bash
uv run ruccourse setup      # first run: login, collect, doctor
uv run ruccourse login      # sign in; asks for credentials the first time
uv run ruccourse collect    # capture course payloads from the browser; adds to the list
uv run ruccourse courses    # list / move / remove captured courses
uv run ruccourse doctor     # offline: what the setup is missing
uv run ruccourse check      # online: is the saved session still good?
uv run ruccourse run        # the selection loop (-y skips the confirmation)
uv run ruccourse run --simulate   # rehearse a night against a fake system
uv run ruccourse paths
uv run ruccourse config list

uv run ruclogin credentials # change credentials, or set them without signing in
uv run ruclogin check       # verify the saved session (read-only)
uv run ruclogin reset       # delete session state and credentials
```

`ruclogin` has its own CLI (`ruclogin login`, `check`, `paths`, ...) for anyone
who installs that package alone; `ruccourse login` is the same sign-in aimed at
`ruccourse`'s own state directory.

### Adding a course later

`collect` adds to the saved list: click only the new course, and it goes in
after the ones already there. Clicking a course that is already on the list is
reported and otherwise ignored. A capture for a different semester replaces the
list, since the old one is for a term that is over; `collect --replace` starts
afresh on demand.

### Signing in

`ruccourse login` (or `ruclogin login`) tries to sign in on its own: it reads the captcha with
`ddddocr` and submits the form, in a headless browser — no window opens unless it
has to. The first time, it asks for your student number
and password, because it has nothing to submit without them — press Enter at
either prompt to skip and sign in at the browser instead.

The password goes to your system keyring. It is only written to the config file
if you pass `--allow-plaintext-password`.

`ruclogin credentials` changes them later, or sets them without signing in.
Both commands want a real terminal so the password is typed rather than passed
around; where that is impossible — a script, a container — they read
`RUCLOGIN_USERNAME` and `RUCLOGIN_PASSWORD` from the environment instead.

When automatic sign-in cannot get there — an unreadable captcha, a second
factor, anything the page refuses for a reason it does not attribute to the
captcha — a browser window opens for you to finish in. Mid-run, with nobody
there to finish, there is no window: the automatic attempt is the whole of it.

It submits at most **three** guesses. Reading the captcha and asking for a fresh
one are free, so a misread is thrown away rather than sent; submitting is the
only thing counted against an account, and a refusal is retried only when the
page says the captcha was the problem. A wrong password is never submitted
twice. See ADR-0004.

### The pre-flight

`doctor`, `check` and the start of `run` all ask the same object the same
question: is this setup worth spending a night on? `doctor` answers from files
alone, `check` and `run` also ask the server.

A run performs it every time and **refuses to start** when the answer is no —
because the faults that matter here are the ones you would not otherwise learn
about until morning. Blocking: no saved session, a session the server rejects, an
empty course list, a course missing the fields a request needs, a list that mixes
semesters, and a list for a semester that is no longer being selected. Advisory,
and stepped over: no captured headers, Playwright not installed, an unwritable
log directory, a rate close to the hard limit.

`--force` starts anyway. It exists for the case where the pre-flight is the thing
that is wrong — most plausibly the semester calendar.

Both `check` commands are read-only: with no saved session they say so and exit
non-zero rather than opening a browser. They distinguish "the server said no" from
"the server did not answer", so a network blip never sends you off to sign in again.

### Rehearsing a night

```bash
uv run ruccourse run --simulate            # three rounds
uv run ruccourse run --simulate --until 23:59   # until a chosen time
```

The simulated academic system is deliberately unkind: its clock is a second or so
off yours, replies take their time, one request in twenty is refused and one in
fifty never arrives. A seat is released on the mark of the next round, so you
can watch the peak win one. Nothing is sent, and the rehearsal runs against a
throwaway state directory — it never writes to your `courses.json`.

It is a rehearsal, not a forecast. The real system is slower, less predictable,
and counts what you send.

### Rounds

Requests do not go out continuously. The window opens `round_lead_seconds` before
every round mark and stays open for `round_window_seconds` — 31 seconds out
of every 5 minutes by default. Between rounds the session is checked once, right
after the round, and the connection pool is opened just before the window, so the
first requests of a round do not pay for a TLS handshake. The window is aligned to
the server's clock, read from the `Date` header of the responses.

### The peak

Seats are released *on* the five-minute mark, so a window is not sent flat. For
`peak_seconds` around the mark — starting 2 seconds before it — requests go out
at `peak_requests_per_second` with as many in flight as that needs; the rest of
the window, the shoulders, is paced at `requests_per_second` as before. With the
defaults that is 60 requests in the six seconds that can win a seat and about
50 across the other 25, where before it was two in the second that mattered.
The connection pool is warmed to the peak's size, because a connection opened
*during* the peak costs a handshake at the one moment it matters.

### Session loss

The academic system expires a session in well under two hours. A run learns of
it from the round itself: a selection request answered with HTTP 401, or sent
back to the sign-on page, is proof, and the run stops the round on the first
one and signs in again there and then — automatically, captcha included, with
nobody at the keyboard. Between rounds there is one check, at the start of the
wait where there is the most room, and none at all when a sign-in could not fit
before the window. A run that cannot sign itself back in stops, sounds the
chime, and says to run `ruccourse login`. See ADR-0005.

### Closure

Some nights, around 23:00, the academic system starts answering every request
with HTTP 404 and stays that way until 06:00. A round that comes back all "not
found" puts the run into **closure**: no more rounds, one probe request every
fifteen minutes in case the night was shorter than usual, and rounds resume at
`reopens_at` (default `06:00`, on the server's clock) or at the first probe
that is answered — whichever comes first. `--until` still ends the run on time.
The session will be long dead by morning; the first check or the first reply
finds that out and signs in again.

### Preference order

Courses are tried in the order `ruccourse courses list` shows, first at the top.
Reorder with `ruccourse courses move 2 1`. This matters beyond taste: the category
quota is shared, so winning a lower choice can spend the quota the top choice
needed. Set `preference_weight` below 1 to aim more of the request budget at the
courses nearer the top.

### Running unattended

```bash
uv run ruccourse run --yes --until 08:00
uv run ruccourse run --yes --from 09:00 --until 12:00   # selection opens at nine
```

`--from` holds the run until the first round can be aimed at the first
five-minute mark at or after that time — the window still opens its usual lead
before the mark, so `--from 09:00` sends its first requests at 08:59:45. The
pre-flight runs at once, so a dead session is found at breakfast rather than at
nine; the status bar counts down to the start. Both flags take `HH:MM` (the
coming one, today or tomorrow) or `YYYY-MM-DD HH:MM`, on this machine's clock.

## Configuration

Settings live in the `config.toml` reported by `ruccourse paths`, and every key can
be overridden with a `RUCCOURSE_*` environment variable.

```bash
uv run ruccourse config list
uv run ruccourse config set requests_per_second 3
```

The **hard limit** of 10 requests per second is not a key. No rate setting may
exceed it, and the settings refuse to load if one does; it is there so that
the tool cannot be made abusive without editing its source, and students have
been penalised for less.

| Key | Default | Meaning |
| --- | --- | --- |
| `requests_per_second` | `2.0` | Target launch rate on the shoulders. At most the hard limit. |
| `max_concurrent_requests` | `8` | In-flight request cap on the shoulders. Requests are issued concurrently, so throughput is not limited by a single round trip. |
| `preference_weight` | `1.0` | Below 1 aims more requests at the top of the course list; `0.5` gives the first choice twice the share of the second. |
| `round_interval_minutes` | `5` | Minutes between selection rounds. Must be `>= 2` and divide 60, since rounds are placed by `minute % round_interval_minutes` and that resets on the hour. |
| `round_lead_seconds` | `15` | Open the sending window this long before each round mark. |
| `round_window_seconds` | `31` | How long the window stays open. With the defaults it runs from `:45` to `:16` around every 5-minute mark. |
| `peak_seconds` | `6` | The peak: how long the fast stretch around the mark lasts. It begins 2s before the mark. `0` disables it. |
| `peak_requests_per_second` | `10.0` | Launch rate inside the peak. At most the hard limit. The in-flight cap during the peak is `peak_requests_per_second × peak_seconds`, and the pool is warmed to that size. |
| `connection_warmup_seconds` | `8.0` | Open the connection pool this long before the window. A cold pool costs a DNS + TCP + TLS handshake on the first requests of a round; opening eight connections measured 3.2-5.2s here, and the pool is now sixty. `0` disables. |
| `burst_seconds` | `20` | With `--burst`, send immediately for this long at startup instead of waiting for a window. These are real selection requests. |
| `acceptance_warning_fraction` | `0.5` | Warn when the slowest course is accepted at less than this fraction of its share of `requests_per_second`. |
| `request_timeout_seconds` | `10.0` | Read/write timeout. A request still waiting holds one of the concurrency slots, so this trades throughput against giving a slow server time to answer; the academic system has been measured taking up to 3.6s on a warm connection. |
| `connect_timeout_seconds` | `15.0` | Budget for opening a connection. DNS + TCP + TLS to `jw.ruc.edu.cn` measures 2-3s when idle and longer under load, which is why it is not shared with the read timeout. |
| `pool_timeout_seconds` | `15.0` | How long a request waits for a free connection. The pool is sized above the in-flight cap, so reaching this means something is stuck. |
| `max_request_retries` | `1` | Retries per request on transport errors. Connect and pool timeouts are never retried: the connection layer is already saturated, and retrying from inside the slot only lengthens the queue. |
| `session_check_timeout_seconds` | `30.0` | Timeout for the one session check between rounds. It runs at the start of the wait, and only when it and a sign-in would both fit before the window. |
| `silent` | `false` | Set to `true` to mute the chime played when a course is won. |
| `notify_url` | *(off)* | Where to tell a phone what the chime tells the room: a seat won, a run that could not sign back in, and the summary. With `{text}` in the URL the message goes there and the URL is fetched (Bark, ServerChan); without, the message is the body of a POST (ntfy, a webhook). `off` clears it. |
| `notify_email` | *(off)* | The same three messages by email, to this address. Needs the three `smtp_*` keys below; `doctor` says which is still missing. |
| `smtp_host` | | The mail provider's SMTP server, e.g. `smtp.qq.com`, `smtp.163.com`. |
| `smtp_port` | `465` | `465` is implicit TLS, `587` STARTTLS — whichever the provider says. |
| `smtp_user` | | The account to send from; usually the same address as `notify_email`. |
| `smtp_password` | | For QQ Mail and 163 this is the SMTP **authorisation code** (授权码) from the mailbox's settings, not the account password. Shown masked by `config`. |
| `reopens_at` | `06:00` | When the academic system comes back after a night of "not found". A run in closure resumes rounds here, on the server's clock. |
| `log_interval_seconds` | `2.0` | How often progress is logged while requests are going out. |

`ruclogin` has its own `config.toml` with `username`, `browser`
(`chromium` / `chrome` / `msedge`), `headless` and timeouts. The password is stored
in the system keyring, never in the config file, unless you explicitly pass
`--allow-plaintext-password`.

### Notifications

The chime only reaches the room the laptop is in. `notify_url` reaches a phone:

```bash
uv run ruccourse config set notify_url "https://api.day.app/YOUR_KEY/{text}"       # Bark
uv run ruccourse config set notify_url "https://sctapi.ftqq.com/YOUR_KEY.send?title=ruccourse&desp={text}"  # ServerChan → WeChat
uv run ruccourse config set notify_url "https://ntfy.sh/your-topic"                 # ntfy, or any webhook
```

Or by email, which needs nothing installed on the phone. Send to yourself
from the same mailbox; for QQ Mail and 163 the password is the SMTP
authorisation code (授权码) from the mailbox's settings, not the account password:

```bash
uv run ruccourse config set notify_email you@qq.com
uv run ruccourse config set smtp_host smtp.qq.com      # smtp.163.com, smtp.ruc.edu.cn, …
uv run ruccourse config set smtp_user you@qq.com
uv run ruccourse config set smtp_password YOUR_AUTH_CODE
```

Either route, or both. Three messages a night at most — `Won 经济学原理I07班`,
the reason a run gave up (a session it could not renew), and the closing summary
— and nothing else: no payload, cookie or token, only course names, times and
counts. A notification that fails is one warning in the log, never a stopped
run. `doctor` shows where they would go — the host, the address — and never a
key or a password. A rehearsal sends none.

## Privacy

Everything stays on your machine. There is no telemetry, no usage reporting and no
remote kill switch — the only hosts contacted are `v.ruc.edu.cn`, `jw.ruc.edu.cn`,
and whatever you put in `notify_url`. Captured headers pass through an allowlist,
and cookies and tokens are never written to the log.

The saved session grants full access to your academic account, so the state
directory, the cookie cache and the config file are written owner-only (`0600`).
Passwords go to the system keyring, never to disk in plain text unless you pass
`--allow-plaintext-password` yourself.

## Watching a run

`ruccourse run` shows a live table — one row per course with its request count,
unproductive share and current state — plus a header line with the send rate, the total
and, between rounds, a countdown to the next one. Warnings and "Selected X" scroll
above the table rather than disturbing it.

Pass `--verbose` (or `--debug`) when you would rather have the raw log stream; the
table is also skipped automatically when output is not a terminal, so piping to a
file or running under cron stays clean. Everything goes to the log file either way.

`ruccourse run` prints a summary on exit — what was secured, what was not, how many
requests and how long — including when you stop it with Ctrl+C. Logs rotate at 5 MB.

### The round record

Every run also leaves a **round record**: one JSONL file under the `records`
directory that `ruccourse paths` reports, named for the moment the run started.
It has a line per round — requests sent, what came back, latency spread, the
server-clock offset, how many requests were in flight at the peak — and a line
for every reply that said anything other than "no seats", placed in seconds
from the five-minute mark it was aimed at. The summary quotes it:

```
Won 经济学原理I07班 at +3.2s from the 13:00 mark (Round 14 of 27, 71 requests, offset -1.4s)
```

Seats are released on the mark, so where in the round a reply landed is the
one number worth tuning by. Nothing from a payload, cookie or token is written
to a record, and they are kept indefinitely (a night is a few kilobytes).

`--simulate` writes the same file, under `records/rehearsals` rather than
among the real ones. `ruccourse tune` reads rehearsals only while no real
round is on record, and says so at the top when it does — so the whole loop,
`run --simulate` then `tune`, can be tried before a night is spent, and a
rehearsal is never mistaken for evidence about the academic system.

## Runtime paths

Runtime files live in the standard per-user directories:

```bash
uv run ruccourse paths
uv run ruclogin paths
```

A self-contained directory can be used instead, which is handy for testing:

```bash
uv run ruccourse run --config-dir ./local-state
```

## Development

```bash
uv sync --all-packages --dev
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest
uv run deptry packages/ruclogin/src/ruclogin --config packages/ruclogin/pyproject.toml
uv run deptry packages/ruccourse/src/ruccourse --config packages/ruccourse/pyproject.toml
uv build packages/ruclogin
uv build packages/ruccourse
```
