from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from platformdirs import user_config_path, user_data_path, user_log_path
from ruclogin.paths import LoginPaths

APP_NAME = "ruccourse"
APP_AUTHOR = "RUC"


@dataclass(frozen=True, slots=True)
class CoursePaths:
    config_dir: Path
    data_dir: Path
    log_dir: Path
    login_paths: LoginPaths

    @classmethod
    def create(cls, config_dir: str | Path | None = None) -> CoursePaths:
        if config_dir is not None:
            base = Path(config_dir).expanduser()
            return cls(
                config_dir=base,
                data_dir=base / "data",
                log_dir=base / "logs",
                login_paths=LoginPaths.create(base / "login"),
            )
        return cls(
            config_dir=user_config_path(APP_NAME, APP_AUTHOR),
            data_dir=user_data_path(APP_NAME, APP_AUTHOR),
            log_dir=user_log_path(APP_NAME, APP_AUTHOR),
            login_paths=LoginPaths.create(),
        )

    @property
    def config_file(self) -> Path:
        return self.config_dir / "config.toml"

    @property
    def courses_file(self) -> Path:
        return self.data_dir / "courses.json"

    @property
    def selected_file(self) -> Path:
        """The seats won, by course name and when: what a won course leaves
        behind when it leaves the course list."""
        return self.data_dir / "selected.json"

    @property
    def headers_file(self) -> Path:
        return self.data_dir / "headers.json"

    @property
    def log_file(self) -> Path:
        return self.log_dir / "ruccourse.log"

    @property
    def runs_dir(self) -> Path:
        """Where Round records go: one file per run, kept for good."""
        return self.log_dir / "runs"

    def run_record_file(self, started: datetime) -> Path:
        return self.runs_dir / f"{started:%Y-%m-%dT%H-%M-%S}.jsonl"

    @property
    def rehearsals_dir(self) -> Path:
        """Where a Simulated run's Round records go: beside the real ones,
        never among them, so that nothing reading `runs_dir` can sum the two."""
        return self.runs_dir / "rehearsals"

    def rehearsal_record_file(self, started: datetime) -> Path:
        return self.rehearsals_dir / f"{started:%Y-%m-%dT%H-%M-%S}.jsonl"

    @property
    def package_ring_file(self) -> Path:
        return Path(__file__).with_name("ring.wav")

    def ensure(self) -> None:
        for path in [self.config_dir, self.data_dir, self.log_dir]:
            path.mkdir(parents=True, exist_ok=True)
        self.login_paths.ensure()


def write_atomically(path: Path, content: str | bytes) -> None:
    """Replace *path* with *content* in one step, or leave it as it was.

    The course list is rewritten the moment a seat is won, at whatever hour
    that is, and a crash between truncating the file and finishing the write
    would leave an empty list -- and a next run that refuses to start. So the
    content goes to a sibling file first and is renamed over the original,
    which the filesystem does whole or not at all.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode("utf-8") if isinstance(content, str) else content
    with NamedTemporaryFile(
        "wb", dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as file:
        try:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        except BaseException:
            os.unlink(file.name)
            raise
    os.replace(file.name, path)
