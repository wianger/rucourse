"""What every test shares."""

from typing import Any

import httpx2
import pytest
from http_mock import HTTPMock


@pytest.fixture
def httpx_mock(monkeypatch: pytest.MonkeyPatch) -> HTTPMock:
    """Every httpx2 client made during the test talks to this instead."""
    mock = HTTPMock()
    real_client = httpx2.AsyncClient

    def client(**kwargs: Any) -> httpx2.AsyncClient:
        kwargs["transport"] = httpx2.MockTransport(mock.handle)
        return real_client(**kwargs)

    monkeypatch.setattr(httpx2, "AsyncClient", client)
    return mock
