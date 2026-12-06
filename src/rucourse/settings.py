from typing import ClassVar

import tomli_w
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from ruclogin.paths import write_atomically
from ruclogin.toml_settings import build, read_table

from .paths import CoursePaths


class CourseSettings(BaseModel):
    HARD_LIMIT: ClassVar[float] = 10.0
    """The Hard limit: the request rate no setting may exceed.

    Not a config key, so the tool cannot be made abusive without editing source.
    """

    requests_per_second: float = Field(default=6.0, gt=0)
    round_interval_minutes: int = Field(default=5, ge=2, le=60)
    # `notify_email` turns email on; the `smtp_*` keys are the sending account.
    notify_email: str = ""
    smtp_host: str = ""
    smtp_port: int = Field(default=465, ge=1, le=65535)
    smtp_user: str = ""
    smtp_password: str = ""
    # An unknown key is an error: ignoring a renamed key would silently keep
    # its default.
    model_config = ConfigDict(extra="forbid")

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
            msg = "应为邮箱地址，或 off"
            raise ValueError(msg)
        return value

    @field_validator("round_interval_minutes")
    @classmethod
    def interval_divides_the_hour(cls, value: int) -> int:
        # Rounds are placed by minute % interval, which resets every hour.
        if 60 % value:
            msg = (
                "round_interval_minutes 必须能整除 60"
                f"（2、3、4、5、6、10、12、15、20、30、60），收到的是 {value}"
            )
            raise ValueError(msg)
        return value

    @field_validator("requests_per_second")
    @classmethod
    def _within_the_hard_limit(cls, value: float) -> float:
        if value > cls.HARD_LIMIT:
            msg = f"超过了每秒 {cls.HARD_LIMIT:g} 个请求的上限"
            raise ValueError(msg)
        return value


def load_settings(paths: CoursePaths | None = None) -> CourseSettings:
    paths = paths or CoursePaths.create()
    paths.ensure()
    data = read_table(paths.config_file, "course")
    return build(CourseSettings, data, None, paths.config_file)


def set_setting(paths: CoursePaths, key: str, value: str) -> object:
    """Change one setting from its typed text and save; return the stored value."""
    data = load_settings(paths).model_dump()
    if key not in data:
        msg = f"没有这项设置：{key}"
        raise ValueError(msg)
    data[key] = _parse_like(data[key], key, value)
    try:
        settings = CourseSettings(**data)
    except ValidationError as exc:
        # Just the typed key's problem, not pydantic's whole report.
        reasons = "; ".join(_reason(error["msg"]) for error in exc.errors())
        msg = f"{key} 不能是 {value!r}：{reasons}"
        raise ValueError(msg) from None
    write_settings(settings, paths)
    # As stored, not as typed: a validator may have normalised it.
    return getattr(settings, key)


def _parse_like(current: object, key: str, value: str) -> object:
    """Read *value* as the type the setting has now, or say why not."""
    try:
        if isinstance(current, int):
            return int(value)
        if isinstance(current, float):
            return float(value)
    except ValueError:
        kind = "整数" if isinstance(current, int) else "数字"
        msg = f"{key} 应为{kind}，收到的是 {value!r}"
        raise ValueError(msg) from None
    return value


def _reason(message: str) -> str:
    """Pydantic's message without its "Value error, " preamble."""
    return message.removeprefix("Value error, ")


def write_settings(settings: CourseSettings, paths: CoursePaths | None = None) -> None:
    paths = paths or CoursePaths.create()
    paths.ensure()
    # Only what differs from the defaults: a default written down would
    # outlive a change to it, and a removed setting would be left behind.
    data = settings.model_dump(exclude_defaults=True)
    write_atomically(paths.config_file, tomli_w.dumps({"course": data}))
