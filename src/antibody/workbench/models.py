"""Finished models: identity, use without their training data, and comparison of two of them."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from numpy.typing import NDArray
from safetensors.numpy import load_file

from antibody.workbench import gate, head
from antibody.workbench.datasets import MAX_CLASSES, Dataset, DatasetError, normalize
from antibody.workbench.features import MAX_VOCABULARY, Featurizer, WordStatistics

FORMAT = "antibody.classifier/1"


class Model(Protocol):
    labels: list[str]
    fingerprint: str

    def probabilities(self, texts: Sequence[str]) -> NDArray[np.float64]: ...


def read(path: Path) -> tuple[dict[str, Any], head.Array]:
    """Read a directory written by ``Experiment.save`` or a JSON file exported by the browser."""
    described = json.loads((path / "model.json" if path.is_dir() else path).read_text())
    stored = load_file(path / "head.safetensors") if path.is_dir() else None
    return check(described if stored is None else described | {"weights": stored["weights"]})


def check(given: Any) -> tuple[dict[str, Any], head.Array]:
    """Validate an untrusted description. Returns it without the weights, and the weights."""
    if not isinstance(given, dict) or given.get("format") != FORMAT:
        raise DatasetError("UNKNOWN_MODEL", "not a classifier exported by this project")
    described = dict(given)
    labels: Any = described.get("labels")
    features = described.get("features")
    if not _names(labels, MAX_CLASSES) or len(labels) < 2 or not isinstance(features, dict):
        raise DatasetError("UNKNOWN_MODEL", "the labels or features are not described")
    weights = _numbers(described.pop("weights", None))
    if weights.ndim != 2 or weights.shape[1] != len(labels):
        raise DatasetError("UNKNOWN_MODEL", "the weights do not match the labels")
    if features.get("kind") == "words":
        vocabulary: Any = described.get("vocabulary")
        idf = _numbers(described.get("idf"))
        if not _names(vocabulary, MAX_VOCABULARY) or idf.shape != (len(vocabulary),):
            raise DatasetError("UNKNOWN_MODEL", "the vocabulary is not usable")
        if weights.shape[0] != len(vocabulary) + 1:
            raise DatasetError("UNKNOWN_MODEL", "the weights do not match the vocabulary")
    elif features.get("kind") != "encoder" or not isinstance(features.get("sha256"), str):
        raise DatasetError("UNKNOWN_MODEL", "the model names no known kind of features")
    return described, weights


def _names(value: Any, most: int) -> bool:
    return (
        isinstance(value, list) and 0 < len(value) <= most
        and all(isinstance(v, str) for v in value) and len(set(value)) == len(value)
    )  # fmt: skip


def _numbers(value: Any) -> NDArray[np.float64]:
    try:
        found = np.asarray(value, dtype=np.float64)
    except (TypeError, ValueError):
        found = np.array(np.nan)
    if not found.size or not np.isfinite(found).all():
        raise DatasetError("UNKNOWN_MODEL", "the model holds values that are not finite numbers")
    return found


class Classifier:
    """A saved linear classifier that answers without its training data."""

    def __init__(
        self, described: dict[str, Any], weights: head.Array, encoder: Featurizer | None = None
    ) -> None:
        self.labels: list[str] = described["labels"]
        self._weights = weights
        self._featurizer: Featurizer
        features = described["features"]
        if features["kind"] == "words":
            self._featurizer = WordStatistics(described["vocabulary"], described["idf"])
        elif encoder is None or encoder.describe()["sha256"] != features["sha256"]:
            raise DatasetError(
                "WRONG_ENCODER",
                f"the model needs the encoder with digest {features['sha256'][:12]}",
            )
        else:
            self._featurizer = encoder
        self.fingerprint = fingerprint(described, weights)

    def probabilities(self, texts: Sequence[str]) -> NDArray[np.float64]:
        found = head.probabilities(head.with_bias(self._featurizer.transform(texts)), self._weights)
        return np.asarray(found)


def fingerprint(described: dict[str, Any], weights: head.Array) -> str:
    """Digest of everything that determines an answer, equal for a directory and a JSON file."""
    features = described["features"]
    digest = hashlib.sha256()
    for names in (described["labels"], described.get("vocabulary", [features.get("sha256")])):
        digest.update(json.dumps(names, ensure_ascii=False, separators=(",", ":")).encode())
    for numbers in (described.get("idf", []), weights):
        digest.update(np.asarray(numbers, dtype="<f8").tobytes())
    return digest.hexdigest()


def compare(
    first: Model, second: Model, dataset: Dataset, limits: gate.Limits | None = None
) -> dict[str, Any]:
    """May ``second`` replace ``first``? Judged by the gate on the test part of ``dataset``.

    Neither model's training data is known here, so a test text that either has seen cannot be
    detected. Texts that the dataset itself also uses for training are left out.
    """
    if set(first.labels) != set(second.labels):
        odd = sorted(set(first.labels) ^ set(second.labels))
        raise DatasetError("DIFFERENT_LABELS", f"only one model knows {', '.join(odd[:5])}")
    labels = first.labels
    seen = {normalize(r.text) for r in dataset.records if r.split != "test"}
    cases = [r for r in dataset.of("test") if r.label in set(labels)]
    unseen = [r for r in cases if normalize(r.text) not in seen]
    if not unseen:
        raise DatasetError("EMPTY_SPLIT", "no test record has a label that the models know")
    limits = limits or gate.Limits()
    if limits.protected_label is not None and limits.protected_label not in labels:
        raise DatasetError("UNKNOWN_LABEL", f"the models have no label “{limits.protected_label}”")
    texts = [r.text for r in unseen]
    truth = np.array([labels.index(r.label) for r in unseen])
    before = first.probabilities(texts)
    after = second.probabilities(texts)[:, [second.labels.index(label) for label in labels]]
    verdict = gate.judge(
        before, after, truth, labels, limits, targets_fixed=0, targets=0, leaked=0,
        changed=first.fingerprint != second.fingerprint,
    )  # fmt: skip
    was, now = before.argmax(1), after.argmax(1)
    changed = [
        {"id": r.record_id, "text": r.text, "label": r.label, "first": labels[a], "second": labels[b]}
        for r, a, b in zip(unseen, was, now, strict=True) if a != b
    ]  # fmt: skip
    return {
        "dataset": dataset.fingerprint, "models": [first.fingerprint, second.fingerprint],
        "limits": asdict(limits), "left_out": len(dataset.of("test")) - len(unseen),
        "verdict": verdict, "changed_answers": changed,
    }  # fmt: skip
