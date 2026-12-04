# rucourse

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
uv tool install rucourse
uv tool install ruclogin
playwright install chromium
```

Or `pip install rucourse ruclogin` into an existing environment, then the same
`playwright install chromium`. Linux is where this is developed and tested;
macOS and Windows have code paths but are untested.

## Quick start

```bash
rucourse setup            # sign in, click each course you want, check the setup
rucourse run              # the real thing
```

## What it does

- Requests go out in **rounds**: the six seconds around each five-minute mark,
  by the academic system's own clock, when seats are released.
- The **pre-flight** refuses to start a night that would be wasted — no
  session, an empty or mixed course list, a semester no longer being selected.
  `rucourse doctor` runs it offline.
- A session that expires is **signed in again automatically**, captcha included.
  A night when the system goes away is waited out, not abandoned.
- A seat won, a run that gave up, and the summary can reach a phone: by
  `notify_url` (Bark, ServerChan, ntfy or any webhook) or by `notify_email`.
- Nothing leaves your machine but requests to the RUC hosts and, if you set
  one, that URL. No telemetry; cookies and tokens never reach the log.

The full account — every command, every setting, how rounds are
timed, what the pre-flight checks — is in the
[workspace README](https://github.com/wianger/rucourse#readme).
