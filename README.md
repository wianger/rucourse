# RUC Course Selection Tool

> For study and reference only. Students have been penalised for using automated
> course selection tools. If you do not understand what this script does or cannot
> assess the risk yourself, do not use it. You assume all risk.

A `uv` workspace with two packages. This is a rewrite of
[panjd123/RUC-CourseSelectionTool](https://github.com/panjd123/RUC-CourseSelectionTool),
maintained at [github.com/wianger/rucource](https://github.com/wianger/rucource).

It contains two packages:

- **`ruclogin`** — opens the real single sign-on page with Playwright and saves the
  authenticated session.
- **`ruccourse`** — replays the captured selection request over async HTTP using
  that saved session.

## Install uv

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

You do **not** need to install Python yourself. This project requires Python 3.14,
and `uv sync` fetches a matching interpreter automatically if the system does not
have one.

## Quick start

```bash
git clone https://github.com/wianger/rucource.git
cd rucource

uv sync --all-packages
uv run playwright install chromium

uv run ruclogin login       # sign in manually; session is saved
uv run ruccourse collect    # click each target course once; payload is captured
uv run ruccourse check      # verify the saved session and captured payload
uv run ruccourse run --warmup
```

## Commands

```bash
uv run ruclogin login       # interactive sign-in, saves storage_state
uv run ruclogin check       # verify the saved session (read-only)
uv run ruclogin paths       # where everything lives
uv run ruclogin reset       # delete session state and credentials

uv run ruccourse collect    # capture course payloads from the browser
uv run ruccourse check      # preflight: courses, headers, semester, session
uv run ruccourse run        # the selection loop (-y skips the confirmation)
uv run ruccourse paths
uv run ruccourse doctor     # quick health table
uv run ruccourse config list
```

Both `check` commands are read-only: with no saved session they say so and exit
non-zero rather than opening a browser. `ruccourse check` also verifies that every
captured course still carries the fields a request needs, and warns when the course
list belongs to a semester that is no longer current — a stale `courses.json` would
otherwise pass a session check and then be rejected all night.

## Configuration

Settings live in the `config.toml` reported by `ruccourse paths`, and every key can
be overridden with a `RUCCOURSE_*` environment variable.

```bash
uv run ruccourse config list
uv run ruccourse config set requests_per_second 3
```

| Key | Default | Meaning |
| --- | --- | --- |
| `requests_per_second` | `2.0` | Target launch rate, bounded by `request_speed_hard_limit`. |
| `max_concurrent_requests` | `8` | In-flight request cap. Requests are issued concurrently, so throughput is not limited by a single round trip. |
| `gap` | `5` | Minutes between selection rounds. Must be `>= 2`. |
| `warmup_seconds` | `20` | With `--warmup`, skip the idle window for this long at startup. |
| `enabled_dynamic_requests` | `false` | Nudge the launch rate toward the target; never exceeds the hard limit. |
| `request_timeout_seconds` | `15.0` | Per-request HTTP timeout. |
| `max_request_retries` | `2` | Retries per request on transport errors. |
| `silent` | `true` | Set to `false` to play a chime on success. |
| `log_interval_seconds` | `2.0` | How often progress is logged while requests are going out. |

`ruclogin` has its own `config.toml` with `username`, `browser`
(`chromium` / `chrome` / `msedge`), `headless` and timeouts. The password is stored
in the system keyring, never in the config file, unless you explicitly pass
`--allow-plaintext-password`.

## Privacy

Everything stays on your machine. There is no telemetry, no usage reporting and no
remote kill switch — the only hosts contacted are `v.ruc.edu.cn` and
`jw.ruc.edu.cn`. Captured headers pass through an allowlist, and cookies and tokens
are never written to the log.

The saved session grants full access to your academic account, so the state
directory, the cookie cache and the config file are written owner-only (`0600`).
Passwords go to the system keyring, never to disk in plain text unless you pass
`--allow-plaintext-password` yourself.

## Watching a run

`ruccourse run` shows a live table — one row per course with its request count,
rejection rate and current state — plus a header line with the send rate, the total
and, between rounds, a countdown to the next one. Warnings and "Selected X" scroll
above the table rather than disturbing it.

Pass `--verbose` (or `--debug`) when you would rather have the raw log stream; the
table is also skipped automatically when output is not a terminal, so piping to a
file or running under cron stays clean. Everything goes to the log file either way.

`ruccourse run` prints a summary on exit — what was secured, what was not, how many
requests and how long — including when you stop it with Ctrl+C. Logs rotate at 5 MB.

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
uv build packages/ruclogin
uv build packages/ruccourse
```
