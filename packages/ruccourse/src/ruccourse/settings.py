from __future__ import annotations

import math
import tomllib
from collections.abc import Mapping
from datetime import time
from pathlib import Path
from typing import Any, cast

import tomli_w
from pydantic import Field, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .paths import CoursePaths

# How long before the mark the Peak begins. A request takes a moment to
# arrive, and the server's clock is known to within about half a second, so a
# Peak that started on the mark would have its first requests land after it.
PEAK_LEAD_SECONDS = 2


class CourseSettings(BaseSettings):
    requests_per_second: float = Field(default=2.0, gt=0)
    enabled_dynamic_requests: bool = False
    log_interval_seconds: float = Field(default=2.0, gt=0)
    round_interval_minutes: int = Field(default=5, ge=2, le=60)
    # The sending window used to be an accident of two magic numbers. It opens
    # `round_lead_seconds` before every round mark and stays open for
    # `round_window_seconds`; the defaults reproduce the old :45-to-:16 window.
    round_lead_seconds: int = Field(default=15, ge=0)
    round_window_seconds: int = Field(default=31, gt=0)
    # The Peak: the few seconds of a window around the mark, when seats are
    # actually released, sent at this rate with as many requests in flight as
    # that needs. It starts PEAK_LEAD_SECONDS before the mark and runs for
    # `peak_seconds`; the rest of the window -- the Shoulders -- is paced at
    # `requests_per_second` as before.
    peak_seconds: int = Field(default=6, ge=0)
    peak_requests_per_second: float = Field(default=10.0, gt=0)
    # 1.0 shares requests equally; below 1 aims more of them at the courses
    # nearer the top of courses.json. 0.5 gives the first choice twice the
    # share of the second, four times the third, and so on.
    priority_weight: float = Field(default=1.0, gt=0, le=1)
    loss_warning_threshold: float = Field(default=0.5, gt=0)
    # A run is meant to be left alone; the chime is the only thing that says a
    # seat was won while you were doing something else. Set true to mute it.
    silent: bool = False
    # When the academic system comes back after answering "not found" all
    # night. A run in Closure resumes rounds here on the server's clock. The
    # default is the observed fact; it is a setting because facts change.
    reopens_at: time = time(6, 0)
    # How often a run in Closure asks whether the night was shorter than
    # usual. One request each time, so cheap; but each is a real request.
    closure_probe_minutes: int = Field(default=15, ge=1)
    # Read/write only. A selection request that has not answered in a few
    # seconds is not going to, and waiting on it pins a concurrency slot that
    # could have been carrying live requests through the round -- but the
    # academic system has been measured answering in up to 3.6s on a warm
    # connection, so the margin here cannot be thin.
    request_timeout_seconds: float = Field(default=10.0, gt=0)
    # Opening a connection is a different job with a different budget: DNS,
    # TCP and TLS to jw.ruc.edu.cn measured 2.0-2.3s idle and longer under
    # load. Sharing one number with the read timeout turned every slow
    # handshake into a failed request.
    connect_timeout_seconds: float = Field(default=15.0, gt=0)
    # Waiting for a free connection is never worth failing over: the pool is
    # sized above the in-flight cap, so reaching this means something is stuck.
    pool_timeout_seconds: float = Field(default=15.0, gt=0)
    max_request_retries: int = Field(default=1, ge=0)
    burst_seconds: int = Field(default=20, ge=0)
    request_speed_hard_limit: float = Field(default=10.0, gt=0)
    # One check per Interlude, right after the round, where there is the most
    # slack. Ten seconds produced 322 "did not complete" warnings across
    # twenty real runs; with a single check there is room to be patient.
    session_check_timeout_seconds: float = Field(default=30.0, gt=0)
    # Opening eight connections to jw.ruc.edu.cn measured 3.2s idle and 5.2s
    # under load, so five seconds of lead was not enough for the warm-up to
    # finish before the window it was meant to prepare.
    connection_warmup_seconds: float = Field(default=8.0, ge=0)
    max_concurrent_requests: int = Field(default=8, ge=1, le=64)

    # An unknown key is an error, not something to skip past. Ignoring one
    # means a config file that says `gap = 3` after a rename keeps its default
    # of 5 in silence, and the only symptom is a round that opens at the wrong
    # minute -- days later, in the dark, on the one night it mattered.
    model_config = SettingsConfigDict(
        env_prefix="RUCCOURSE_",
        extra="forbid",
    )

    @field_validator("round_interval_minutes")
    @classmethod
    def gap_divides_the_hour(cls, value: int) -> int:
        # Rounds are placed by minute % interval, which resets at the top of
        # every hour. An interval that does not divide 60 leaves a short,
        # misaligned block there, and the window lands somewhere it was never
        # meant to.
        if 60 % value:
            msg = (
                "round_interval_minutes must divide 60 "
                f"(2, 3, 4, 5, 6, 10, 12, 15, 20, 30, 60), got {value}"
            )
            raise ValueError(msg)
        return value

    @property
    def peak_inflight_cap(self) -> int:
        """The most requests a Peak can have in flight at once.

        Every request launched during the Peak could still be waiting when
        it ends, so this is the launch count: rate times length. Not
        `max_concurrent_requests`, which is sized for the Shoulders and
        would cap the Peak at a fraction of its rate -- eight slots over a
        3.6s reply is 2.2 req/s, whatever the rate setting says.
        """
        return max(
            self.max_concurrent_requests,
            math.ceil(self.peak_requests_per_second * self.peak_seconds),
        )

    @model_validator(mode="after")
    def window_fits_in_the_gap(self) -> CourseSettings:
        period = self.round_interval_minutes * 60
        if self.round_lead_seconds + self.round_window_seconds > period:
            msg = (
                f"round_lead_seconds + round_window_seconds must fit in the "
                f"round interval ({period}s), got {self.round_lead_seconds} + "
                f"{self.round_window_seconds}"
            )
            raise ValueError(msg)
        return self

    @model_validator(mode="after")
    def peak_fits_in_the_window(self) -> CourseSettings:
        if self.requests_per_second > self.request_speed_hard_limit:
            msg = (
                f"requests_per_second={self.requests_per_second} exceeds "
                f"request_speed_hard_limit={self.request_speed_hard_limit}"
            )
            raise ValueError(msg)
        if self.peak_requests_per_second > self.request_speed_hard_limit:
            msg = (
                f"peak_requests_per_second={self.peak_requests_per_second} exceeds "
                f"request_speed_hard_limit={self.request_speed_hard_limit}"
            )
            raise ValueError(msg)
        after_mark = self.round_window_seconds - self.round_lead_seconds
        if self.peak_seconds and (
            self.round_lead_seconds < PEAK_LEAD_SECONDS
            or self.peak_seconds - PEAK_LEAD_SECONDS > after_mark
        ):
            msg = (
                f"a peak of {self.peak_seconds}s starting {PEAK_LEAD_SECONDS}s "
                "before the mark does not fit in the window "
                f"(lead {self.round_lead_seconds}s, {after_mark}s after the mark)"
            )
            raise ValueError(msg)
        return self


def _read_toml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("rb") as file:
        data = cast(object, tomllib.load(file))
    if not isinstance(data, dict):
        return {}
    data_map = cast(Mapping[str, Any], data)
    course_data = data_map.get("course", data_map)
    if not isinstance(course_data, dict):
        return {}
    return dict(cast(Mapping[str, Any], course_data))


def load_settings(
    paths: CoursePaths | None = None,
    overrides: dict[str, Any] | None = None,
) -> CourseSettings:
    paths = paths or CoursePaths.create()
    paths.ensure()
    data = _read_toml(paths.config_file)
    if overrides:
        data.update(
            {key: value for key, value in overrides.items() if value is not None}
        )
    try:
        return CourseSettings(**data)
    except ValidationError as exc:
        raise _settings_error(exc, paths.config_file) from exc


def _settings_error(exc: ValidationError, config_file: Path) -> ValueError:
    """Say which key is wrong and where it lives, not just that one is.

    A pydantic report names the field and nothing else, which is no help when
    the field came out of a file the user has to go and find.
    """
    unknown = [
        str(error["loc"][0])
        for error in exc.errors()
        if error["type"] == "extra_forbidden" and error["loc"]
    ]
    if unknown:
        known = ", ".join(CourseSettings.model_fields)
        return ValueError(
            f"Unknown setting(s) {', '.join(unknown)} in {config_file}. "
            f"Remove or rename them. Known settings: {known}"
        )
    return ValueError(f"Invalid settings in {config_file}:\n{exc}")


def set_setting(paths: CoursePaths, key: str, value: str) -> object:
    """Change one setting from its text form, as typed, and save. Returns
    the value as stored."""
    data = load_settings(paths).model_dump()
    if key not in data:
        msg = f"Unknown config key: {key}"
        raise ValueError(msg)
    current = data[key]
    if isinstance(current, bool):
        data[key] = value.lower() in {"1", "true", "yes", "y", "on"}
    elif isinstance(current, int):
        data[key] = int(value)
    elif isinstance(current, float):
        data[key] = float(value)
    else:
        data[key] = value
    write_settings(CourseSettings(**data), paths)
    return data[key]


def write_settings(settings: CourseSettings, paths: CoursePaths | None = None) -> None:
    paths = paths or CoursePaths.create()
    paths.ensure()
    with paths.config_file.open("wb") as file:
        tomli_w.dump({"course": settings.model_dump()}, file)


def migrate_settings(paths: CoursePaths | None = None) -> bool:
    paths = paths or CoursePaths.create()
    paths.ensure()
    if paths.config_file.exists():
        return False
    write_settings(load_settings(paths), paths)
    return True
