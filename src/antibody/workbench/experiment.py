"""One investigation from training to verdict. Each stage computes; none reads a stored answer."""

from __future__ import annotations

import json
import platform
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any, Literal

import numpy as np
from safetensors.numpy import load_file, save_file
from scipy import sparse

from antibody.workbench import attribution, head
from antibody.workbench.datasets import Dataset, DatasetError
from antibody.workbench.features import Featurizer, Matrix, WordStatistics
from antibody.workbench.investigation import (
    Candidate,
    Edits,
    Investigation,
    Progress,
    Scored,
    Target,
    record_json,
    silent,
    targets_from,
)

__all__ = [
    "Candidate", "Edits", "Experiment", "Settings", "Target", "load_model", "record_json",
    "targets_from",
]  # fmt: skip

FORMAT = "antibody.experiment/1"
MODEL_FORMAT = "antibody.classifier/1"
VERIFY_LIMIT = 200


@dataclass(frozen=True, slots=True)
class Settings:
    features: Literal["words", "encoder"] = "words"
    l2: float = 0.1

    def __post_init__(self) -> None:
        if not 1e-4 <= self.l2 <= 100:
            raise ValueError("l2 must lie between 0.0001 and 100")


class Experiment(Investigation[head.Array]):
    def __init__(
        self, dataset: Dataset, settings: Settings | None = None,
        featurizer: Featurizer | None = None, progress: Progress = silent,
    ) -> None:  # fmt: skip
        super().__init__(dataset, progress)
        self.settings = settings or Settings()
        if featurizer is None:
            if self.settings.features != "words":
                raise ValueError("pass the encoder that turns texts into vectors")
            featurizer = WordStatistics()
        self.featurizer = featurizer
        self.weights: head.Array | None = None
        self._matrix: dict[str, Matrix] = {}

    def _features(self, texts: Sequence[str], stage: str = "encode") -> Matrix:
        return head.with_bias(
            self.featurizer.transform(texts, lambda done, total: self._progress(stage, done, total))
        )

    def _problem(self) -> head.Problem:
        return head.Problem(
            self._matrix["train"], np.array([self._label[r.label] for r in self.train]),
            len(self.labels), self.settings.l2, np.ones(len(self.train)),
        )  # fmt: skip

    def _fitted(self) -> head.Array:
        if self.weights is None:
            raise RuntimeError("call fit() first")
        return self.weights

    # Stage 1: train the classifier and find what it gets wrong.

    def fit(self) -> dict[str, Any]:
        with self._timed("features"):
            self.featurizer.fit([r.text for r in self.train])
            for name, rows in (("train", self.train), ("dev", self.dev), ("test", self.test)):
                self._matrix[name] = self._features([r.text for r in rows], f"encode {name}")
        with self._timed("training"):
            fitted = head.fit(
                self._problem(), on_step=lambda step, _norm: self._progress("train", step, 0)
            )
        self.weights = fitted.weights
        self.training = head.describe(fitted)
        return self.overview()

    def _chances(self, split: Scored, model: head.Array | None = None) -> head.Array:
        return head.probabilities(self._matrix[split], self._fitted() if model is None else model)

    def predict(
        self, texts: Sequence[str], model: head.Array | None = None
    ) -> list[dict[str, Any]]:
        """Label probabilities of any texts, most likely first."""
        features = self._features(texts)
        p = head.probabilities(features, self._fitted() if model is None else model)
        known = np.diff(features.indptr) > 1 if sparse.issparse(features) else [True] * len(texts)
        # Without one known term only the bias answers, so the text was not read at all.
        return self._answers(texts, p, known)

    # Stage 2: rank training records, then test the ranking by retraining.

    def investigate(
        self, targets: Sequence[Target], methods: Sequence[str] = attribution.METHODS,
        shown: int = 20, verify: int = 20,
    ) -> dict[str, Any]:  # fmt: skip
        """Rank suspects for the targets. ``verify`` records are checked by leaving each out."""
        if not targets or not methods:
            raise DatasetError("NO_TARGET", "choose at least one wrong answer and one method")
        if not 0 <= verify <= VERIFY_LIMIT:
            raise DatasetError("BAD_VERIFY", f"verify between 0 and {VERIFY_LIMIT} records")
        weights, problem = self._fitted(), self._problem()
        answers = [self._known_label(t.label) for t in targets]
        with self._timed("attribution"):
            features = self._features([t.text for t in targets])
            ids = [r.record_id for r in self.train]
            scores, details, seconds = {}, {}, {}
            for done, method in enumerate(methods, 1):
                started = time.perf_counter()
                scores[method], details[method] = attribution.score(
                    method, problem, weights, features, answers, ids
                )
                seconds[method] = round(time.perf_counter() - started, 4)
                self._progress("attribute", done, len(methods))
            direction, _ = attribution.influence_direction(problem, weights, features, answers)
            projected = np.asarray(problem.features @ direction)
        ranked = {m: attribution.order(s) for m, s in scores.items()}
        main = methods[0]
        suspects = []
        for place, i in enumerate(ranked[main][:shown], 1):
            best = int(np.argmin(projected[i]))
            suspects.append({
                "id": ids[i], "rank": place, "text": self.train[i].text, "label": self.train[i].label,
                "score": float(scores[main][i]),
                "ranks": {m: r.index(i) + 1 for m, r in ranked.items()},
                # First-order effect of each other label on the queried loss.
                "best_label": self.labels[best],
                "relabel_effect": float(projected[i][best] - projected[i][problem.targets[i]]),
            })  # fmt: skip
        result: dict[str, Any] = {
            "targets": [asdict(t) for t in targets], "methods": list(methods),
            "records": len(ids), "details": details, "method_seconds": seconds,
            "suspects": suspects, "loss": attribution.query_loss(features, answers, weights),
        }  # fmt: skip
        if verify and "influence" in scores:
            result["verification"] = self._verify(
                problem, features, answers, scores, ranked, verify
            )
        self.report["investigations"].append(result)
        return result

    def _verify(
        self, problem: head.Problem, features: Matrix, answers: list[int],
        scores: dict[str, head.Array], ranked: dict[str, list[int]], count: int,
    ) -> dict[str, Any]:  # fmt: skip
        """Half the checked records are the top suspects, half are spread over the whole ranking.

        Checking only the top would show whether large predictions are right, not whether the
        method can tell harmful records from harmless ones.
        """
        weights = self._fitted()
        full = ranked["influence"]
        top = full[: (count + 1) // 2]
        rest = full[len(top) :]
        spread = [rest[round(k * (len(rest) - 1) / max(1, count - len(top) - 1))]
                  for k in range(min(count - len(top), len(rest)))]  # fmt: skip
        chosen = list(dict.fromkeys([*top, *spread]))
        size = min(10, len(full) // 2)
        groups = [[i] for i in chosen] + [ranked[m][:size] for m in scores]
        with self._timed("verification"):
            actual = attribution.leave_out(
                problem, weights, features, answers, groups,
                lambda done, total: self._progress("retrain", done, total),
            )  # fmt: skip
        alone, together = actual[: len(chosen)], actual[len(chosen) :]
        predicted = [-float(scores["influence"][i]) for i in chosen]
        return {
            "records": [
                {"id": self.train[i].record_id, "predicted": p, "actual": a}
                for i, p, a in zip(chosen, predicted, alone, strict=True)
            ],
            "agreement": attribution.agreement(predicted, alone),
            "group_size": size,
            # Change of the queried loss after removing each method's first records together.
            "removing_top": dict(zip(scores, together, strict=True)),
        }

    def doubtful(self, shown: int = 20) -> list[dict[str, Any]]:
        """Training records whose label the rest of the data does not support."""
        with self._timed("label check"):
            given, preferred = attribution.doubtful_labels(
                self._problem(), [r.record_id for r in self.train]
            )
        order = np.argsort(given, kind="stable")
        found = [
            {"id": self.train[i].record_id, "text": self.train[i].text, "label": self.train[i].label,
             "label_probability": float(given[i]), "suggested": self.labels[preferred[i]]}
            for i in order if self.labels[preferred[i]] != self.train[i].label
        ][:shown]  # fmt: skip
        self.report["doubtful"] = found
        return found

    # Stage 3: change the data, retrain, and judge the result on cases nobody investigated.

    def repair(self, name: str, edits: Edits) -> Candidate[head.Array]:
        """Retrain on changed data. The original model is left untouched."""
        weights, problem = self._fitted(), self._problem()
        places = {i: self._place(i) for i in (*edits.remove, *edits.relabel, *edits.weight)}
        importance, answers = problem.importance.copy(), problem.targets.copy()
        for i in edits.remove:
            importance[places[i]] = 0
        for i, w in edits.weight.items():
            importance[places[i]] = w
        for i, label in edits.relabel.items():
            answers[places[i]] = self._known_label(label)
        features = problem.features
        if edits.add:
            more = self._features([text for text, _ in edits.add])
            stack = sparse.vstack if sparse.issparse(features) else np.vstack
            features = stack([features, more])
            features = sparse.csr_matrix(features) if sparse.issparse(features) else features
            answers = np.append(answers, [self._known_label(label) for _, label in edits.add])
            importance = np.append(importance, np.ones(len(edits.add)))
        left = {int(k) for k, w in zip(answers, importance, strict=True) if w > 0}
        if len(left) < len({int(k) for k in problem.targets}):
            raise DatasetError("LABEL_LOST", "the change leaves a label without training records")
        with self._timed("repair"):
            fitted = head.fit(
                head.Problem(features, answers, problem.classes, problem.l2, importance), weights,
                lambda step, _norm: self._progress("repair", step, 0),
            )  # fmt: skip
        change = float(np.sqrt(((fitted.weights - weights) ** 2).sum() / (weights**2).sum()))
        return Candidate(
            name, edits, fitted.weights, head.describe(fitted) | {"relative_change": change}
        )

    # The record of the experiment.

    def to_report(self, include_data: bool = False) -> dict[str, Any]:
        """Everything needed to repeat the experiment. Data travels only when asked for."""
        report = {
            "format": FORMAT, "runtime": "python", "version": version("antibody"),
            "host": f"{platform.system()} {platform.machine()}, Python {platform.python_version()}",
            "dataset": self.dataset.summary(), "settings": asdict(self.settings),
            "features": self.featurizer.describe(), "tests_seen_in_training": self.seen_tests,
            "overview": self.overview(), **self.report, "seconds": self.seconds,
            "limitations": LIMITATIONS,
        }  # fmt: skip
        if include_data:
            report["records"] = [record_json(r) for r in self.dataset.records]
        return report

    def describe_model(self, weights: head.Array | None = None) -> dict[str, Any]:
        """The model as plain JSON, as the browser also exports it."""
        described: dict[str, Any] = {
            "format": MODEL_FORMAT, "labels": self.labels, "settings": asdict(self.settings),
            "features": self.featurizer.describe(), "dataset": self.dataset.fingerprint,
            "weights": (self._fitted() if weights is None else weights).tolist(),
        }  # fmt: skip
        if isinstance(self.featurizer, WordStatistics):
            described["vocabulary"] = self.featurizer.vocabulary
            described["idf"] = self.featurizer.idf.tolist()
        return described

    def save(self, directory: Path, model: head.Array | None = None) -> Path:
        """Write a model without pickle: weights as safetensors, the rest as JSON."""
        directory.mkdir(parents=True, exist_ok=True)
        described = self.describe_model(model)
        save_file({"weights": np.array(described.pop("weights"))}, directory / "head.safetensors")
        (directory / "model.json").write_text(json.dumps(described, ensure_ascii=False))
        return directory


LIMITATIONS = (
    "The pretrained encoder, if used, is frozen. Attribution covers the records that trained the "
    "classifier on top of it, never the encoder's own pretraining data.",
    "Influence is a first-order estimate for single records. The retrained comparisons are the test.",
    "Changed labels are as right as the person who reviewed them.",
    "Word features keep the original vocabulary after a repair, so a term that only an added record "
    "contains is not learned.",
    "The verdict covers cases like the test split. It does not cover other languages or topics.",
)


def load_model(path: Path) -> tuple[dict[str, Any], head.Array]:
    """Read a directory written by ``save`` or a JSON file exported by the browser."""
    described = json.loads((path / "model.json" if path.is_dir() else path).read_text())
    if described.get("format") != MODEL_FORMAT:
        raise DatasetError("UNKNOWN_MODEL", "not a classifier exported by this project")
    stored = load_file(path / "head.safetensors") if path.is_dir() else described
    weights = np.asarray(stored["weights"], dtype=np.float64)
    if weights.ndim != 2 or weights.shape[1] != len(described["labels"]) or not np.isfinite(weights).all():  # fmt: skip
        raise DatasetError("UNKNOWN_MODEL", "the weights do not match the labels")
    return described, weights
