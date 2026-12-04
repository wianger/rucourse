"""What every test shares."""

import pytest

from rucourse.settings import CourseSettings


@pytest.fixture(autouse=True)
def unlimited(monkeypatch: pytest.MonkeyPatch) -> None:
    """The suite runs whole nights in seconds, and needs rates the Hard limit
    would refuse. The limit is deliberately not a setting, so it is raised
    here, for every test, the one way it can be; the tests about the limit
    itself read the raised value and stay true at either."""
    monkeypatch.setattr(CourseSettings, "HARD_LIMIT", 1000.0)
