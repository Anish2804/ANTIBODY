"""Resource profiles: threads, request rate and the longest time of a background job."""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, PositiveFloat, PositiveInt

FILE = Path("configs/profiles.yaml")
DEFAULT = "laptop"


class JobMinutes(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    diagnosis: PositiveFloat
    attribution: PositiveFloat
    training: PositiveFloat
    evaluation: PositiveFloat
    lab: PositiveFloat

    def seconds(self) -> dict[str, float]:
        return {kind: minutes * 60 for kind, minutes in self.model_dump().items()}


class Profile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    threads: PositiveInt
    runs_per_minute: PositiveInt
    job_minutes: JobMinutes


def load(name: str, path: Path = FILE) -> Profile:
    profiles = yaml.safe_load(path.read_text())
    if name not in profiles:
        raise SystemExit(f"unknown profile {name!r}; {path} has {', '.join(profiles)}")
    return Profile.model_validate(profiles[name])


def current() -> Profile:
    """The chosen profile. ``ANTIBODY_THREADS`` and ``ANTIBODY_RUNS_PER_MINUTE`` override it."""
    chosen = load(os.environ.get("ANTIBODY_PROFILE", DEFAULT))
    overrides = {
        field: int(os.environ[name])
        for field, name in (("threads", "ANTIBODY_THREADS"), ("runs_per_minute", "ANTIBODY_RUNS_PER_MINUTE"))
        if name in os.environ
    }  # fmt: skip
    return Profile.model_validate({**chosen.model_dump(), **overrides})
