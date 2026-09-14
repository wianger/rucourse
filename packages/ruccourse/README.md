# ruccourse

Automated RUC course selection. It replays the request the browser would have
sent, aimed at the moments when seats are released, using a session that
[`ruclogin`](https://pypi.org/project/ruclogin/) signs in and keeps alive.

> ⚠️ For study and reference only. Students have been penalised for using
> automated course selection tools. If you cannot assess that risk yourself, do
> not use it. You assume all risk.

## Install

Needs Python 3.12 or newer. As a standalone tool, with
[uv](https://docs.astral.sh/uv/) fetching the interpreter for you:

```bash
uv tool install ruccourse
uv tool install ruclogin
playwright install chromium
```

Or `pip install ruccourse ruclogin` into an existing environment, then the same
`playwright install chromium`. Linux is where this is developed and tested;
macOS and Windows have code paths but are untested.

## Quick start

```bash
ruccourse setup            # sign in, click each course you want, check the setup
ruccourse run --simulate   # rehearse a night in a few seconds; nothing is sent
ruccourse run              # the real thing
ruccourse tune             # the morning after: what the records say
```

`ruccourse` on its own opens the app: a transcript, a prompt, and a sidebar of
your courses. Every subcommand works there without the prefix, and `/` opens
the menu.

## What it does

- Requests go out in **rounds**, aimed by the academic system's own clock at
  the five-minute marks when seats are released, with a short fast **peak**
  around the mark and nothing between rounds.
- The **pre-flight** refuses to start a night that would be wasted — no
  session, an empty or mixed course list, a semester no longer being selected.
  `ruccourse doctor` runs it offline.
- A session that expires is **signed in again automatically**, captcha included.
  A night when the system goes away is waited out, not abandoned.
- Every run leaves a **round record**; `ruccourse tune` reads it and says what
  to change.
- A seat won, a run that gave up, and the summary can reach a phone: by
  `notify_url` (Bark, ServerChan, ntfy or any webhook) or by `notify_email`.
- Nothing leaves your machine but requests to the RUC hosts and, if you set
  one, that URL. No telemetry; cookies and tokens never reach the log.

The full account — every command, every setting, how rounds and the peak are
timed, what the pre-flight checks — is in the
[workspace README](https://github.com/wianger/rucource#readme).
