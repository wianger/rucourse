# Ship the fake academic system, and let users run against it

`ruccourse.simulation` is a working model of jw.ruc.edu.cn — a clock that
disagrees with ours, replies that take their time, refusals under load, a seat
released at a chosen second — and it is part of the installed package rather
than a test fixture. `ruccourse run --simulate` puts a whole night through it in
a few seconds.

## Why it is not just a test helper

The thing a stranger most needs is the thing they cannot get: evidence, before
the night that matters, that their setup would have worked. The real answer
takes eight hours and cannot be repeated. `--simulate` is the only way to
answer it in the time someone actually has, and the machinery to do it already
had to exist for the invariants in `tests/test_ruccourse_invariants.py` — the
extra cost is a flag and a summary table, not a simulator.

It also does something a pre-flight cannot. `PreFlight` checks that the pieces
are present and current; a simulated run exercises the pieces *together*, which
is where every timing bug this tool has had actually lived.

## What it costs

Public surface. A simulator that ships is a simulator people will file bugs
about, and every future change to the window, the Interlude or the pacer now
has a second consumer to keep working. That is accepted deliberately: the
alternative was a test fixture that could not be pointed at a user's own
`courses.json`, which is precisely the question worth answering.

It is also a promise that has to be kept honest. A simulation that flattered
the academic system would be worse than none, because someone would trust it —
so the shipped defaults are deliberately unkind (a clock 1.4s out, one request
in twenty refused, one in fifty lost), and the output says plainly that the
real system is slower and less predictable.

## Consequences worth knowing before you change it

A simulated run uses a throwaway state directory. It must never write to the
user's `courses.json`: a rehearsal that damaged the thing being rehearsed would
be the worst possible bug in a feature whose whole promise is that it is safe.

`--simulate` skips the pre-flight, on purpose. A stale course list or a missing
session is exactly the state someone is in when they want to see the mechanism
work, and refusing them at that moment would deny them the one command that
could have taught them anything.
