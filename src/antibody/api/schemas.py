"""Request bodies. None of them can name an actor, role, tenant or approval."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from antibody.assistant.pipeline import RunInput
from antibody.services.patches import PatchItem

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Identifier = Annotated[str, Field(pattern=r"^[a-z]{2,5}_[0-9a-f]{16}$")]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Body):
    tenant: str = Field(max_length=64)
    login: str = Field(max_length=64)
    password: str = Field(max_length=256)


class CreateRun(Body):
    input: RunInput
    task_time: date
    # "stable" keeps the caller out of a staged release.
    profile: Literal["released", "stable"] = "released"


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
    # The text is deleted after 30 days, and no training record is made from it.
    personal: bool = False


class TruthReview(Body):
    verdict: Literal["CONFIRMED", "INVALID_FEEDBACK", "DISPUTED"]
    reference: Answer | None = None
    evidence_ref: str = Field(min_length=1, max_length=100)
    rationale: str = Field(min_length=1, max_length=1000)


class CloseIncident(Body):
    rationale: str = Field(min_length=1, max_length=1000)


class JoinIncident(Body):
    canonical_id: Identifier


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
    # ``cosine`` ignores gradient length, so records the model finds hard do not lead every list.
    algorithm: Literal["dot", "cosine"] = "dot"
    checkpoints: Literal["informative", "last", "all"] = "informative"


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


Text = Annotated[str, Field(min_length=1, max_length=2_000)]
LabelName = Annotated[str, Field(min_length=1, max_length=100)]
RecordId = Annotated[str, Field(pattern=r"^r[0-9]{5,}$")]


class LanguageTraining(Body):
    rank: int = Field(default=8, ge=1, le=64)
    learning_rate: float = Field(default=1e-3, ge=1e-6, le=0.1)
    epochs: int = Field(default=2, ge=1, le=10)


class LabSettings(Body):
    features: Literal["words", "encoder", "language"] = "words"
    l2: float = Field(default=0.1, ge=1e-4, le=100)
    language: LanguageTraining = LanguageTraining()


class CreateExperiment(Body):
    dataset_id: Identifier
    settings: LabSettings = LabSettings()
    planted: float = Field(default=0, ge=0, le=0.4)


class ImportDataset(Body):
    name: str = Field(pattern=r"^[\w.-]{1,96}(/[\w.-]{1,96})?$")
    config: str | None = Field(default=None, max_length=100)
    text: str | None = Field(default=None, max_length=200)
    label: str | None = Field(default=None, max_length=200)
    split: str | None = Field(default=None, max_length=200)


class LabTarget(Body):
    text: Text
    label: LabelName
    record_id: RecordId | None = None


Targets = Annotated[list[LabTarget], Field(min_length=1, max_length=25)]


class Predict(Body):
    kind: Literal["predict"]
    texts: list[Text] = Field(min_length=1, max_length=100)


class Investigate(Body):
    kind: Literal["investigate"]
    targets: Targets
    methods: list[Literal["influence", "gradient", "checkpoints", "neighbours", "random"]] = Field(
        default=["influence", "gradient", "checkpoints", "neighbours", "random"],
        min_length=1,
        max_length=5,
    )
    shown: int = Field(default=20, ge=1, le=200)
    verify: int = Field(default=12, ge=0, le=100)


class Doubtful(Body):
    kind: Literal["doubtful"]
    shown: int = Field(default=20, ge=1, le=200)


class LabEdits(Body):
    remove: list[RecordId] = Field(default=[], max_length=1000)
    relabel: dict[RecordId, LabelName] = Field(default={}, max_length=1000)
    weight: dict[RecordId, Annotated[float, Field(gt=0, le=100)]] = Field(
        default={}, max_length=1000
    )
    add: list[tuple[Text, LabelName]] = Field(default=[], max_length=100)


class LabLimits(Body):
    min_cases: int = Field(default=200, ge=1)
    max_broken: float = Field(default=0.02, ge=0, le=1)
    max_accuracy_loss: float = Field(default=0.01, ge=0, le=1)
    max_label_drop: float = Field(default=0.05, ge=0, le=1)
    min_label_cases: int = Field(default=20, ge=1)
    max_calibration_increase: float = Field(default=0.02, ge=0, le=1)
    protected_label: LabelName | None = None


class Compare(Body):
    kind: Literal["compare"]
    edits: LabEdits
    targets: Targets
    limits: LabLimits = LabLimits()


Stage = Annotated[Predict | Investigate | Doubtful | Compare, Field(discriminator="kind")]

MODEL_NAME = r"^[\w][\w .-]{0,79}$"


class KeepModel(Body):
    name: str = Field(pattern=MODEL_NAME)
    stage_id: Identifier


class CompareModels(Body):
    first: Identifier
    second: Identifier
    dataset_id: Identifier
    limits: LabLimits = LabLimits()
