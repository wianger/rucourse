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
- **`rucourse`** — replays the captured selection request over async HTTP using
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

uv run rucourse setup            # sign in, click each course you want, check the setup
uv run rucourse run
```

## Commands

```bash
uv run rucourse setup      # first run: login, collect, doctor
uv run rucourse login      # sign in; asks for credentials the first time
uv run rucourse collect    # capture course payloads from the browser; adds to the list
uv run rucourse courses    # list / move / remove captured courses
uv run rucourse doctor     # offline: what the setup is missing
uv run rucourse check      # online: is the saved session still good?
uv run rucourse run        # the selection loop (-y skips the confirmation)
uv run rucourse paths
uv run rucourse config list

uv run ruclogin credentials # change credentials, or set them without signing in
uv run ruclogin check       # verify the saved session (read-only)
uv run ruclogin reset       # delete session state and credentials
```

`ruclogin` has its own CLI (`ruclogin login`, `check`, `paths`, ...) for anyone
who installs that package alone; `rucourse login` is the same sign-in aimed at
`rucourse`'s own state directory.

### Adding a course later

`collect` adds to the saved list: click only the new course, and it goes in
after the ones already there. Clicking a course that is already on the list is
reported and otherwise ignored. A capture for a different semester replaces the
list, since the old one is for a term that is over; `collect --replace` starts
afresh on demand.

### Signing in

`rucourse login` (or `ruclogin login`) tries to sign in on its own: it reads the captcha with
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

### Rounds

Seats are released on every five-minute mark of the academic system's clock, so
requests go out only in the six seconds around it -- from two seconds before --
at no more than ten a second, shared equally between the courses. Between rounds
nothing is sent but one session check and, just before the next round, a few
connections being opened.

### Session loss

The academic system expires a session in well under two hours. A run learns of
it from the round itself: a selection request answered with HTTP 401, or sent
back to the sign-on page, is proof, and the run stops the round on the first
one and signs in again there and then — automatically, captcha included, with
nobody at the keyboard. Between rounds there is one check, at the start of the
wait where there is the most room, and none at all when a sign-in could not fit
before the window. A run that cannot sign itself back in stops, sounds the
chime, and says to run `rucourse login`. See ADR-0005.

### Closure

Some nights, around 23:00, the academic system starts answering every request
with HTTP 404 and stays that way until 06:00. A round that comes back all "not
found" puts the run into **closure**: no more rounds, one probe request every
fifteen minutes in case the night was shorter than usual, and rounds resume at
06:00 on the server's clock or at the first probe
that is answered — whichever comes first. `--until` still ends the run on time.
The session will be long dead by morning; the first check or the first reply
finds that out and signs in again.

### Preference order

`rucourse courses move 2 1` reorders the list. The order is yours to keep: every
course gets the same share of requests.

### Running unattended

```bash
uv run rucourse run --yes --until 08:00
uv run rucourse run --yes --from 09:00 --until 12:00   # selection opens at nine
```

`--from` holds the run until the first round can be aimed at the first
five-minute mark at or after that time — the window still opens its usual lead
before the mark, so `--from 09:00` sends its first requests at 08:59:58. The
pre-flight runs at once, so a dead session is found at breakfast rather than at
nine; the status bar counts down to the start. Both flags take `HH:MM` (the
coming one, today or tomorrow) or `YYYY-MM-DD HH:MM`, on this machine's clock.

## Configuration

Settings live in the `config.toml` reported by `rucourse paths`, and every key can
be overridden with a `RUCOURSE_*` environment variable.

```bash
uv run rucourse config list
uv run rucourse config set requests_per_second 3
```

The **hard limit** of 10 requests per second is not a key. No rate setting may
exceed it, and the settings refuse to load if one does; it is there so that
the tool cannot be made abusive without editing its source, and students have
been penalised for less.

| Key | Default | Meaning |
| --- | --- | --- |
| `requests_per_second` | `10` | At most the hard limit. |
| `round_interval_minutes` | `5` | Minutes between selection rounds. Must be `>= 2` and divide 60, since rounds are placed by `minute % round_interval_minutes` and that resets on the hour. |
| `silent` | `false` | Set to `true` to mute the chime played when a course is won. |
| `notify_url` | *(off)* | Where to tell a phone what the chime tells the room: a seat won, a run that could not sign back in, and the summary. With `{text}` in the URL the message goes there and the URL is fetched (Bark, ServerChan); without, the message is the body of a POST (ntfy, a webhook). `off` clears it. |
| `notify_email` | *(off)* | The same three messages by email, to this address. Needs the three `smtp_*` keys below; `doctor` says which is still missing. |
| `smtp_host` | | The mail provider's SMTP server, e.g. `smtp.qq.com`, `smtp.163.com`. |
| `smtp_port` | `465` | `465` is implicit TLS, `587` STARTTLS — whichever the provider says. |
| `smtp_user` | | The account to send from; usually the same address as `notify_email`. |
| `smtp_password` | | For QQ Mail and 163 this is the SMTP **authorisation code** (授权码) from the mailbox's settings, not the account password. Shown masked by `config`. |

`ruclogin` has its own `config.toml` with `username`, `browser`
(`chromium` / `chrome` / `msedge`), `headless` and timeouts. The password is stored
in the system keyring, never in the config file, unless you explicitly pass
`--allow-plaintext-password`.

### Notifications

The chime only reaches the room the laptop is in. `notify_url` reaches a phone:

```bash
uv run rucourse config set notify_url "https://api.day.app/YOUR_KEY/{text}"       # Bark
uv run rucourse config set notify_url "https://sctapi.ftqq.com/YOUR_KEY.send?title=rucourse&desp={text}"  # ServerChan → WeChat
uv run rucourse config set notify_url "https://ntfy.sh/your-topic"                 # ntfy, or any webhook
```

Or by email, which needs nothing installed on the phone. Send to yourself
from the same mailbox; for QQ Mail and 163 the password is the SMTP
authorisation code (授权码) from the mailbox's settings, not the account password:

```bash
uv run rucourse config set notify_email you@qq.com
uv run rucourse config set smtp_host smtp.qq.com      # smtp.163.com, smtp.ruc.edu.cn, …
uv run rucourse config set smtp_user you@qq.com
uv run rucourse config set smtp_password YOUR_AUTH_CODE
```

Either route, or both. Three messages a night at most — `Won 经济学原理I07班`,
the reason a run gave up (a session it could not renew), and the closing summary
— and nothing else: no payload, cookie or token, only course names, times and
counts. A notification that fails is one warning in the log, never a stopped
run. `doctor` shows where they would go — the host, the address — and never a
key or a password.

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

`rucourse run` shows what it is doing, when seats are released next, the session,
and the last reply for each course. Every round leaves one line. Pass `--verbose`
or `--debug` for the log stream instead. The log file has it all either way.

## Runtime paths

Runtime files live in the standard per-user directories:

```bash
uv run rucourse paths
uv run ruclogin paths
```

A self-contained directory can be used instead, which is handy for testing:

```bash
uv run rucourse run --config-dir ./local-state
```

## Development

```bash
uv sync --all-packages --dev
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest
uv run deptry packages/ruclogin/src/ruclogin --config packages/ruclogin/pyproject.toml
uv run deptry packages/rucourse/src/rucourse --config packages/rucourse/pyproject.toml
uv build packages/ruclogin
uv build packages/rucourse
```
