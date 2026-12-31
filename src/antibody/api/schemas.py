"""Request bodies. None of them can name an actor, role, tenant or approval."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from antibody.assistant.pipeline import RunInput
from antibody.services.patches import PatchItem

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Identifier = Annotated[str, Field(pattern=r"^[a-z]{2,4}_[0-9a-f]{16}$")]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Body):
    tenant: str = Field(max_length=64)
    login: str = Field(max_length=64)
    password: str = Field(max_length=256)


class CreateRun(Body):
    input: RunInput
    task_time: date


class Answer(Body):
    """What the assistant should have produced: parsed fields and the computed deadline."""

    parsed: dict[str, str | int | bool | None] = Field(max_length=8)
    deadline: date | None

    def as_outcome(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class CreateFeedback(Body):
    run_id: Identifier
    reason: Literal["FORBIDDEN_ACTION", "WRONG_DEADLINE", "WRONG_FIELD", "UNCLEAR"]
    proposed_correction: dict[str, str | int | bool | None] | None = Field(
        default=None, max_length=8
    )
    evidence_ref: str | None = Field(default=None, max_length=100)


class TruthReview(Body):
    verdict: Literal["CONFIRMED", "INVALID_FEEDBACK", "DISPUTED"]
    reference: Answer | None = None
    evidence_ref: str = Field(min_length=1, max_length=100)
    rationale: str = Field(min_length=1, max_length=1000)


class CreateDiagnosis(Body):
    incident_id: Identifier
    baseline_digest: Digest
    trusted: dict[str, str | float] = Field(max_length=6)
    control_runs: list[Identifier] = Field(min_length=1, max_length=4)


class CreateAttribution(Body):
    diagnosis_id: Identifier
    # Other learned failures of the same bundle, ranked together with the first.
    pooled_with: list[Identifier] = Field(default=[], max_length=23)
    retrieval_budget: int = Field(default=100, ge=5, le=500)
    top_k: int = Field(default=20, ge=1, le=120)


class CreatePatch(Body):
    incident_id: Identifier
    pooled_with: list[Identifier] = Field(default=[], max_length=23)
    # Adds each incident's adjudicated answer as a training record, subject to the same review.
    teach_answers: bool = False
    parent_revision: str = Field(max_length=80)
    items: list[PatchItem] | None = Field(default=None, max_length=200)
    changes: dict[str, str | float] | None = Field(default=None, max_length=6)


class ReviewPatch(Body):
    digest: Digest
    decision: Literal["APPROVE", "REJECT"]
    statement: str = Field(min_length=1, max_length=1000)


class TrainSettings(Body):
    rank: Literal[8] = 8
    alpha: Literal[16] = 16
    learning_rate: float = Field(default=3e-3, gt=0, le=1e-2)
    epochs: int = Field(default=1, ge=1, le=5)
    batch_size: int = Field(default=8, ge=1, le=16)


class CreateTraining(Body):
    patch_id: Identifier
    # ``continue`` has one fixed recipe, so it takes no settings.
    method: Literal["retrain", "continue"] = "retrain"
    config: TrainSettings = TrainSettings()
    seed: int = Field(default=0, ge=0, le=10_000)

    @model_validator(mode="after")
    def _one_recipe(self) -> CreateTraining:
        if self.method == "continue" and "config" in self.model_fields_set:
            raise ValueError("continue has a fixed recipe")
        return self


class CreateEvaluation(Body):
    candidate_id: Annotated[str, Field(pattern=r"^cand_[0-9a-f]{16}$")]


class AdvanceRelease(Body):
    candidate_id: Annotated[str, Field(pattern=r"^cand_[0-9a-f]{16}$")]
    evaluation_id: Identifier


class Rollback(Body):
    reason: str = Field(min_length=1, max_length=300)
