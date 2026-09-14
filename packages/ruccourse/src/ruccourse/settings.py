from __future__ import annotations

import math
from datetime import time
from typing import Any, ClassVar

import tomli_w
from pydantic import Field, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from ruclogin.toml_settings import build, read_table

from .paths import CoursePaths, write_atomically

# How long before the mark the Peak begins. A request takes a moment to
# arrive, and the server's clock is known to within about half a second, so a
# Peak that started on the mark would have its first requests land after it.
PEAK_LEAD_SECONDS = 2


class CourseSettings(BaseSettings):
    HARD_LIMIT: ClassVar[float] = 10.0
    """The Hard limit: the request rate no setting may exceed.

    The ancestor project capped its speed so that the tool could not be made
    abusive without editing its source, and students have been penalised for
    less. A config key would be no cap at all, so this is not one.
    """

    requests_per_second: float = Field(default=2.0, gt=0)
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
    preference_weight: float = Field(default=1.0, gt=0, le=1)
    acceptance_warning_fraction: float = Field(default=0.5, gt=0)
    # A run is meant to be left alone; the chime is the only thing that says a
    # seat was won while you were doing something else. Set true to mute it.
    silent: bool = False
    # The chime only reaches the room. This URL reaches a phone: a seat won,
    # a run that could not sign back in, and the summary are sent to it. With
    # `{text}` in it the message is put there and the URL fetched (Bark,
    # ServerChan); without, the message is the body of a POST (ntfy, a
    # webhook). Empty means off.
    notify_url: str = ""
    # The same three messages by email. `notify_email` is the address they
    # go to and the setting that turns it on; the `smtp_*` keys are the
    # account they go from. For QQ Mail and 163 the password is the SMTP
    # authorisation code (授权码), not the account password. Port 465 is
    # implicit TLS, 587 STARTTLS.
    notify_email: str = ""
    smtp_host: str = ""
    smtp_port: int = Field(default=465, ge=1, le=65535)
    smtp_user: str = ""
    smtp_password: str = ""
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

    @field_validator("notify_url")
    @classmethod
    def _notify_url_is_http_or_off(cls, value: str) -> str:
        value = value.strip()
        if value.lower() in ("", "off", "none"):
            return ""
        if not value.lower().startswith(("http://", "https://")):
            msg = "must be an http(s) URL, or off"
            raise ValueError(msg)
        return value

    @field_validator("notify_email", "smtp_host", "smtp_user", "smtp_password")
    @classmethod
    def _off_means_empty(cls, value: str) -> str:
        """A config key cannot hold nothing; "off" is the word for it."""
        value = value.strip()
        return "" if value.lower() in ("off", "none") else value

    @field_validator("notify_email")
    @classmethod
    def _an_address_has_an_at(cls, value: str) -> str:
        if value and "@" not in value:
            msg = "must be an email address, or off"
            raise ValueError(msg)
        return value

    @field_validator("round_interval_minutes")
    @classmethod
    def interval_divides_the_hour(cls, value: int) -> int:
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
    def window_fits_in_the_interval(self) -> CourseSettings:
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
        for key in ("requests_per_second", "peak_requests_per_second"):
            if getattr(self, key) > self.HARD_LIMIT:
                msg = (
                    f"{key}={getattr(self, key)} exceeds the hard limit of "
                    f"{self.HARD_LIMIT:g} req/s, which no setting may"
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


def load_settings(
    paths: CoursePaths | None = None,
    overrides: dict[str, Any] | None = None,
) -> CourseSettings:
    paths = paths or CoursePaths.create()
    paths.ensure()
    data = read_table(paths.config_file, "course")
    return build(CourseSettings, data, overrides, paths.config_file)


TRUE_WORDS = frozenset({"1", "true", "yes", "y", "on"})
FALSE_WORDS = frozenset({"0", "false", "no", "n", "off"})


def set_setting(paths: CoursePaths, key: str, value: str) -> object:
    """Change one setting from its text form, as typed, and save. Returns
    the value as stored."""
    data = load_settings(paths).model_dump()
    if key not in data:
        msg = f"Unknown config key: {key}"
        raise ValueError(msg)
    data[key] = _parse_like(data[key], key, value)
    try:
        settings = CourseSettings(**data)
    except ValidationError as exc:
        # The one key that was typed, and what is wrong with it -- not the
        # whole report pydantic writes for a model.
        reasons = "; ".join(_reason(error["msg"]) for error in exc.errors())
        msg = f"{key} cannot be {value!r}: {reasons}"
        raise ValueError(msg) from None
    write_settings(settings, paths)
    # As stored, not as typed: a validator may have normalised it.
    return getattr(settings, key)


def _parse_like(current: object, key: str, value: str) -> object:
    """Read *value* as the type the setting has now, or say why not.

    A bool that read anything unfamiliar as false stored `silent = false`
    for a typed "maybe" without a word, and the chime woke someone.
    """
    if isinstance(current, bool):
        word = value.strip().lower()
        if word in TRUE_WORDS:
            return True
        if word in FALSE_WORDS:
            return False
        msg = f"{key} must be true or false, got {value!r}"
        raise ValueError(msg)
    try:
        if isinstance(current, int):
            return int(value)
        if isinstance(current, float):
            return float(value)
    except ValueError:
        kind = "a whole number" if isinstance(current, int) else "a number"
        msg = f"{key} must be {kind}, got {value!r}"
        raise ValueError(msg) from None
    return value


def _reason(message: str) -> str:
    """Pydantic's message without its "Value error, " preamble."""
    return message.removeprefix("Value error, ")


def write_settings(settings: CourseSettings, paths: CoursePaths | None = None) -> None:
    paths = paths or CoursePaths.create()
    paths.ensure()
    write_atomically(
        paths.config_file, tomli_w.dumps({"course": settings.model_dump()})
    )


def migrate_settings(paths: CoursePaths | None = None) -> bool:
    paths = paths or CoursePaths.create()
    paths.ensure()
    if paths.config_file.exists():
        return False
    write_settings(load_settings(paths), paths)
    return True
