from __future__ import annotations

import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

import tomli_w
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from .paths import CoursePaths


class CourseSettings(BaseSettings):
    requests_per_second: float = Field(default=2.0, gt=0)
    enabled_dynamic_requests: bool = False
    log_interval_seconds: float = Field(default=2.0, gt=0)
    gap: int = Field(default=5, ge=2)
    reject_warning_threshold: float = Field(default=0.5, gt=0)
    silent: bool = True
    request_timeout_seconds: float = Field(default=15.0, gt=0)
    max_request_retries: int = Field(default=2, ge=0)
    warmup_seconds: int = Field(default=20, ge=0)
    request_speed_hard_limit: float = Field(default=10.0, gt=0)
    cookies_check_interval_seconds: int = Field(default=10, gt=0)
    max_concurrent_requests: int = Field(default=8, ge=1, le=64)

    model_config = SettingsConfigDict(
        env_prefix="RUCCOURSE_",
        extra="ignore",
    )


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
    return CourseSettings(**data)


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
