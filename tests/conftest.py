"""What every test shares."""

from typing import Any

import httpx2
import pytest
from http_mock import HTTPMock

from rucourse.settings import CourseSettings


@pytest.fixture(autouse=True)
def unlimited(monkeypatch: pytest.MonkeyPatch) -> None:
    """The suite runs whole nights in seconds, and needs rates the Hard limit
    would refuse. The limit is deliberately not a setting, so it is raised
    here, for every test, the one way it can be; the tests about the limit
    itself read the raised value and stay true at either."""
    monkeypatch.setattr(CourseSettings, "HARD_LIMIT", 1000.0)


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
