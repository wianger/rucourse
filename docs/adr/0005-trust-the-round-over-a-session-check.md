# Learn of a lost Session from the Round, not from a check

A selection request the academic system answers with "unauthorised", or sends
back to the sign-on page, is proof the Session is gone. The run treats it as
such — its own Outcome, answered by an immediate automatic sign-in — and the
Interlude keeps a single check, right after the Round, with a thirty-second
timeout. The check every ten seconds is gone.

## Why not keep polling

1.0.0a2 checked the session every ten seconds between Rounds, and its
changelog defends that closely. Twenty real runs then produced 322 warnings of
"Session check did not complete; keeping the session" — one line in seven of
the whole log — several per minute at times, some of them racing the Window
they were meant to protect. The check was not telling us anything the Round
would not tell us for free, and it was often not telling us anything at all.

Meanwhile an HTTP 401 on a real selection request was being classified as
*Refused* — "the university declined" — which is the one reading that sends
the user tuning the wrong setting, and which is how a dead Session could sit
inside a Window unrecognised.

## The trade

One check per Interlude, placed where there is the most slack, costs one
request per Round and leaves four minutes for a sign-in. What is given up: a
Session that dies in the last minutes of an Interlude is discovered by the
first reply of the next Window and the automatic sign-in (about twenty
seconds) eats that Round. With sessions measured to last one to two hours,
that is one lost Round in every twelve to twenty-four, against the certainty
that the check itself can no longer cost a Round.

The alternative on the table was a longer timeout and the same frequency. It
was rejected because the problem was frequency and placement, not patience.
