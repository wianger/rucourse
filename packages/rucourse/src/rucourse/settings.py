from __future__ import annotations

from typing import Any, ClassVar

import tomli_w
from pydantic import Field, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from ruclogin.toml_settings import build, read_table

from .paths import CoursePaths, write_atomically


class CourseSettings(BaseSettings):
    HARD_LIMIT: ClassVar[float] = 10.0
    """The Hard limit: the request rate no setting may exceed.

    The ancestor project capped its speed so that the tool could not be made
    abusive without editing its source, and students have been penalised for
    less. A config key would be no cap at all, so this is not one.
    """

    requests_per_second: float = Field(default=10.0, gt=0)
    round_interval_minutes: int = Field(default=5, ge=2, le=60)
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
    # An unknown key is an error, not something to skip past. Ignoring one
    # means a config file that says `gap = 3` after a rename keeps its default
    # of 5 in silence, and the only symptom is a round that opens at the wrong
    # minute -- days later, in the dark, on the one night it mattered.
    model_config = SettingsConfigDict(
        env_prefix="RUCOURSE_",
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

    @field_validator("requests_per_second")
    @classmethod
    def _within_the_hard_limit(cls, value: float) -> float:
        if value > cls.HARD_LIMIT:
            msg = f"exceeds the hard limit of {cls.HARD_LIMIT:g} requests a second"
            raise ValueError(msg)
        return value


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
