"""What every investigation has in common, whatever kind of model it trains and repairs."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from antibody.workbench import gate
from antibody.workbench.datasets import Dataset, DatasetError, Record, bucket, normalize

Scored = Literal["dev", "test"]
Progress = Callable[[str, int, int], None]


def silent(_stage: str, _done: int, _total: int) -> None:
    pass


@dataclass(frozen=True, slots=True)
class Target:
    """An input whose correct answer is known and which the model should get right."""

    text: str
    label: str
    record_id: str | None = None


@dataclass(frozen=True, slots=True)
class Edits:
    """A reviewed change to the training data. Records not named stay as they are."""

    remove: tuple[str, ...] = ()
    relabel: dict[str, str] = field(default_factory=dict)
    weight: dict[str, float] = field(default_factory=dict)
    add: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        named = [*self.remove, *self.relabel, *self.weight]
        if len(named) != len(set(named)):
            raise DatasetError("CONTRADICTORY_EDITS", "one record has two different changes")
        if not named and not self.add:
            raise DatasetError("NO_EDITS", "choose at least one change")
        if any(not 0 < w <= 100 for w in self.weight.values()):
            raise DatasetError("BAD_WEIGHT", "weights lie above 0 and at most at 100")

    def to_json(self) -> dict[str, Any]:
        return {"remove": list(self.remove), "relabel": self.relabel, "weight": self.weight,
                "add": [list(a) for a in self.add]}  # fmt: skip

    @classmethod
    def from_json(cls, value: dict[str, Any]) -> Edits:
        return cls(
            tuple(value.get("remove", ())), dict(value.get("relabel", {})),
            dict(value.get("weight", {})), tuple((a[0], a[1]) for a in value.get("add", ())),
        )  # fmt: skip


@dataclass(frozen=True, slots=True)
class Candidate[M]:
    """A repaired model beside the change that produced it."""

    name: str
    edits: Edits
    model: M
    training: dict[str, Any]


class Investigation[M](ABC):
    """Splits, failures and verdicts. ``M`` identifies a trained model; None means the original."""

    def __init__(self, dataset: Dataset, progress: Progress = silent) -> None:
        self.dataset = dataset
        self.labels = dataset.labels
        self._label = {label: k for k, label in enumerate(self.labels)}
        self.train, self.dev = dataset.of("train"), dataset.of("dev")
        known = {normalize(r.text) for r in (*self.train, *self.dev)}
        # A test case the model or the investigator has seen says nothing about new ones.
        self.test = [r for r in dataset.of("test") if normalize(r.text) not in known]
        self.seen_tests = len(dataset.of("test")) - len(self.test)
        if not self.test:
            raise DatasetError("EMPTY_SPLIT", "every test row also occurs in train or dev")
        self._position = {r.record_id: i for i, r in enumerate(self.train)}
        self._progress = progress
        self.seconds: dict[str, float] = {}
        self.training: dict[str, Any] = {}
        self.report: dict[str, Any] = {"investigations": [], "candidates": []}

    @abstractmethod
    def fit(self) -> dict[str, Any]:
        """Train the original model and return the overview."""

    @abstractmethod
    def _chances(self, split: Scored, model: M | None = None) -> NDArray[np.float64]:
        """Probability of every label for every case of a split."""

    @abstractmethod
    def predict(self, texts: Sequence[str], model: M | None = None) -> list[dict[str, Any]]:
        """Label probabilities of any texts, most likely first."""

    @abstractmethod
    def investigate(
        self, targets: Sequence[Target], *, shown: int = 20, verify: int = 20
    ) -> dict[str, Any]:
        """Rank training records for wrong answers; ``verify`` of them are checked by retraining."""

    @abstractmethod
    def doubtful(self, shown: int = 20) -> list[dict[str, Any]]:
        """Training records whose label is probably wrong, most doubtful first."""

    @abstractmethod
    def repair(self, name: str, edits: Edits) -> Candidate[M]:
        """Train a second model on changed data. The original is left untouched."""

    @abstractmethod
    def to_report(self, include_data: bool = False) -> dict[str, Any]:
        """Everything needed to repeat the experiment. Data travels only when asked for."""

    @abstractmethod
    def save(self, directory: Path, model: M | None = None) -> Path:
        """Write a model without pickle."""

    def on_progress(self, progress: Progress) -> None:
        self._progress = progress

    @contextmanager
    def _timed(self, name: str) -> Iterator[None]:
        started = time.perf_counter()
        yield
        self.seconds[name] = round(
            self.seconds.get(name, 0) + time.perf_counter() - started, 4
        )  # fmt: skip

    def overview(self) -> dict[str, Any]:
        return {
            "training": self.training, "dev": self._score("dev"), "test": self._score("test"),
            "failures": self.failures(),
        }  # fmt: skip

    def _truth(self, split: Scored) -> NDArray[np.int64]:
        rows = self.dev if split == "dev" else self.test
        return np.array([self._label[r.label] for r in rows])

    def _score(self, split: Scored) -> dict[str, Any]:
        return gate.metrics(self._chances(split), self._truth(split), self.labels)

    def failures(self) -> list[dict[str, Any]]:
        """Wrong answers on dev, most confident first. Test failures stay hidden on purpose."""
        found = [
            {
                "id": r.record_id, "text": r.text, "label": r.label,
                "answer": self.labels[int(row.argmax())], "confidence": float(row.max()),
                "label_probability": float(row[self._label[r.label]]),
            }
            for r, row in zip(self.dev, self._chances("dev"), strict=True)
            if self.labels[int(row.argmax())] != r.label
        ]  # fmt: skip
        return sorted(found, key=lambda f: (-float(str(f["confidence"])), str(f["id"])))

    def _answers(
        self, texts: Sequence[str], p: NDArray[np.float64], read: Sequence[bool]
    ) -> list[dict[str, Any]]:
        return [
            {
                "text": text, "answer": self.labels[int(row.argmax())],
                "confidence": float(row.max()), "read": bool(seen),
                "probabilities": {
                    self.labels[k]: float(row[k]) for k in np.argsort(-row, kind="stable")[:5]
                },
            }
            for text, row, seen in zip(texts, p, read, strict=True)
        ]  # fmt: skip

    def judge(
        self, candidate: Candidate[M], targets: Sequence[Target], limits: gate.Limits | None = None
    ) -> dict[str, Any]:
        """Both models answer the targets and every test case again."""
        limits = limits or gate.Limits()
        if limits.protected_label is not None:
            self._known_label(limits.protected_label)
        with self._timed("evaluation"):
            texts = [t.text for t in targets]
            before, after = self.predict(texts), self.predict(texts, candidate.model)
            fixed = [a["answer"] == t.label for a, t in zip(after, targets, strict=True)]
            hidden = {normalize(r.text) for r in self.test}
            leaked = sum(normalize(text) in hidden for text, _ in candidate.edits.add)
            verdict = gate.judge(
                self._chances("test"), self._chances("test", candidate.model),
                self._truth("test"), self.labels, limits,
                targets_fixed=sum(fixed), targets=len(targets), leaked=leaked,
                changed=candidate.training["relative_change"] > 1e-9,
            )  # fmt: skip
        standard = asdict(gate.Limits())
        result = {
            "name": candidate.name, "edits": candidate.edits.to_json(),
            "training": candidate.training, "limits": asdict(limits),
            "changed_limits": [k for k, v in asdict(limits).items() if v != standard[k]],
            "targets": [
                {**asdict(t), "before": b["answer"], "after": a["answer"], "fixed": ok,
                 "probability_before": self._chance(b, t), "probability_after": self._chance(a, t)}
                for t, b, a, ok in zip(targets, before, after, fixed, strict=True)
            ],
            "verdict": verdict,
        }  # fmt: skip
        self.report["candidates"].append(result)
        return result

    def compare(
        self, edits: Edits, targets: Sequence[Target], limits: gate.Limits | None = None,
        other_uses: bool = True,
    ) -> list[dict[str, Any]]:  # fmt: skip
        """Judge the reviewed change beside other uses of the same records and a random control.

        Every row is a training run. ``other_uses`` can be dropped; the control always stays.
        """
        named = [*edits.remove, *edits.relabel, *edits.weight]
        plans = {"reviewed": edits}
        if named:
            if other_uses:
                plans["remove instead"] = Edits(remove=tuple(named))
                plans["weight 0.1 instead"] = Edits(weight=dict.fromkeys(named, 0.1))
            others = sorted(
                (r.record_id for r in self.train if r.record_id not in set(named)),
                key=lambda i: bucket(f"control/{i}", 0),
            )
            plans["remove as many random records"] = Edits(remove=tuple(others[: len(named)]))
        seen: list[dict[str, Any]] = []
        results = []
        for name, plan in plans.items():
            if plan.to_json() in seen:
                continue
            seen.append(plan.to_json())
            results.append(self.judge(self.repair(name, plan), targets, limits))
        return results

    @staticmethod
    def _chance(answer: dict[str, Any], target: Target) -> float:
        return float(answer["probabilities"].get(target.label, 0.0))

    def _known_label(self, label: str) -> int:
        if label not in self._label:
            raise DatasetError("UNKNOWN_LABEL", f"the model has no label “{label}”")
        return self._label[label]

    def _place(self, record_id: str) -> int:
        if record_id not in self._position:
            raise DatasetError("UNKNOWN_RECORD", f"{record_id} is not a training record")
        return self._position[record_id]


def targets_from(failures: Sequence[dict[str, Any]]) -> list[Target]:
    return [Target(f["text"], f["label"], f["id"]) for f in failures]


def record_json(r: Record) -> dict[str, str]:
    return {"id": r.record_id, "text": r.text, "label": r.label, "split": r.split}
