"""Tell a phone what the chime tells the room.

The whole point of a run is that nobody is at the terminal, and the chime
only reaches the room the laptop is in. One URL, three messages a night at
most: a seat won, a run that could not sign itself back in, and the summary.
Nothing from a Payload, a cookie or a token ever goes in one -- course names,
times and counts only, the same things the Round record keeps.
"""

from __future__ import annotations

import logging
import threading
from urllib.parse import quote, urlsplit

import httpx

LOGGER = logging.getLogger("ruccourse")

TEXT_PLACEHOLDER = "{text}"
"""Where the message goes in a URL that carries it -- Bark, ServerChan and
their kind take the text in the path or the query. A URL without it gets
the text as the body of a POST, which is what ntfy and a plain webhook read."""


class Notifier:
    """Sends each message from a thread of its own and never waits for the
    answer: a notification that stalls a Round costs the seat it is about."""

    def __init__(self, url: str = "", *, timeout: float = 5.0) -> None:
        self.url = url.strip()
        self.timeout = timeout
        self._threads: list[threading.Thread] = []

    @property
    def enabled(self) -> bool:
        return bool(self.url)

    @property
    def host(self) -> str:
        """Where messages go, without the key that is usually in the path."""
        return urlsplit(self.url).netloc

    def send(self, text: str) -> None:
        if not self.enabled:
            return
        thread = threading.Thread(target=self._deliver, args=(text,), daemon=True)
        self._threads.append(thread)
        thread.start()

    def wait(self, timeout: float | None = None) -> None:
        """Let what is in flight land -- at the end of a run, when there is
        nothing left to stall and the summary is the message that matters."""
        for thread in self._threads:
            thread.join(timeout if timeout is not None else self.timeout)
        self._threads = [t for t in self._threads if t.is_alive()]

    def _deliver(self, text: str) -> None:
        try:
            with httpx.Client(timeout=self.timeout, follow_redirects=True) as client:
                if TEXT_PLACEHOLDER in self.url:
                    response = client.get(
                        self.url.replace(TEXT_PLACEHOLDER, quote(text, safe=""))
                    )
                else:
                    response = client.post(
                        self.url,
                        content=text.encode("utf-8"),
                        headers={"Content-Type": "text/plain; charset=utf-8"},
                    )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            # The message is a courtesy, not the run: one line, never a stop.
            LOGGER.warning("Notification to %s failed: %s", self.host, exc)
