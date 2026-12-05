"""A stand-in for the network: queued answers handed to every httpx2 client.

Each request takes the first queued answer whose method matches; an answer
is used once unless it is reusable.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx2

Answer = Callable[[httpx2.Request], httpx2.Response]


@dataclass
class _Queued:
    answer: Answer
    method: str | None
    reusable: bool


class HTTPMock:
    def __init__(self) -> None:
        self._queue: list[_Queued] = []
        self._requests: list[httpx2.Request] = []

    def add_response(
        self,
        *,
        method: str | None = None,
        status_code: int = 200,
        json: Any = None,
        text: str | None = None,
        headers: dict[str, str] | None = None,
        is_reusable: bool = False,
    ) -> None:
        def answer(_request: httpx2.Request) -> httpx2.Response:
            if json is not None:
                return httpx2.Response(status_code, json=json, headers=headers)
            return httpx2.Response(status_code, text=text or "", headers=headers)

        self.add_callback(answer, method=method, is_reusable=is_reusable)

    def add_exception(
        self, error: Exception, *, method: str | None = None, is_reusable: bool = False
    ) -> None:
        def answer(_request: httpx2.Request) -> httpx2.Response:
            raise error

        self.add_callback(answer, method=method, is_reusable=is_reusable)

    def add_callback(
        self, answer: Answer, *, method: str | None = None, is_reusable: bool = False
    ) -> None:
        self._queue.append(_Queued(answer, method, is_reusable))

    def get_requests(self) -> list[httpx2.Request]:
        return list(self._requests)

    def get_request(self) -> httpx2.Request | None:
        return self._requests[-1] if self._requests else None

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self._requests.append(request)
        for queued in self._queue:
            if queued.method in (None, request.method):
                if not queued.reusable:
                    self._queue.remove(queued)
                return queued.answer(request)
        msg = f"no answer queued for {request.method} {request.url}"
        raise AssertionError(msg)
