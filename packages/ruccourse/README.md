# ruccourse

A CLI for RUC course selection. It replays the request the browser would have sent,
using a session saved by [`ruclogin`](https://github.com/wianger/rucource).

> For study and reference only. Students have been penalised for using automated
> course selection tools. You assume all risk.

## Install

Needs Python 3.14. As a standalone tool (recommended — `uv` fetches the interpreter
for you; install uv from https://docs.astral.sh/uv/):

```bash
uv tool install ruccourse
uv tool install ruclogin
ruccourse doctor
```

Or into an existing environment with `pip install ruccourse`. Either way, download
the browser once with `playwright install chromium`.

## Usage

```bash
ruclogin login       # save an authenticated session first

ruccourse collect    # click each target course once; the payload is captured
ruccourse check      # preflight: courses, headers, session
ruccourse run --burst
```

`collect` opens a browser and watches for the course selection request, printing
each course as it is captured so a missed click is obvious immediately. Only the
request payload and an allowlisted set of headers are kept — never credentials.

`check` is read-only: it validates the captured payloads and the saved session, and
reports that you are signed out rather than opening a browser.

While it runs you get a live table: one row per course with request count, unproductive share
rate and current state, plus a countdown between rounds. `--verbose` swaps it for the
raw log stream, and it is skipped automatically when output is not a terminal.

`run` issues requests concurrently at the configured rate, retries courses that have
no seats, drops each course once it is resolved, and re-authenticates on its own if
the session expires while it is idling between rounds.

## Configuration

```bash
ruccourse config list
ruccourse config set requests_per_second 3
```

Key settings: `requests_per_second`, `max_concurrent_requests`,
`round_interval_minutes` (minutes between rounds, `>= 2`), `burst_seconds`,
`request_timeout_seconds` and `silent`.
Any of them can also be set through a `RUCCOURSE_*` environment variable. The
workspace README has the full table.

Runtime files (config, course list, headers, logs) live in the standard per-user
directories — run `ruccourse paths` to see them, or pass `--config-dir` to keep
everything in one folder.

## Privacy

No telemetry. Nothing is reported anywhere; the only hosts contacted are the RUC
ones. Cookies and tokens never reach the log file.

## Success chime

Set `silent = false` to hear a chime when a course is secured. Playback uses
whatever the platform already provides (`winsound` on Windows, `afplay` on macOS,
`paplay`/`aplay`/`ffplay` on Linux) — no extra dependency to install.
