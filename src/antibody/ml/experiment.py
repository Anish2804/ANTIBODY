"""The controlled repair experiment: train arms, attribute failures, retrain, compare.

Every stage writes one JSON file and is skipped if that file exists, so an interrupted run
continues where it stopped. Selection methods see training records and reviewed discovery
incidents only. The fault manifest is opened by ``score_selection`` and the simulated reviewer.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np

from antibody.data.build import read_jsonl
from antibody.data.frames import Example
from antibody.evals import scoring
from antibody.ml import attribution, lm, retrieval, training

SELECTORS = ("gradient", "gradient_cosine", "bm25", "dense", "fusion", "random")
REPAIR_ARMS = ("gradient", "bm25", "dense", "random")


@dataclass(frozen=True, slots=True)
class Plan:
    """Frozen before any lockbox result is read."""

    seeds: tuple[int, ...]
    review_budget: int
    max_incidents: int
    train: training.TrainConfig


def write_json(path: Path, value: Any) -> None:
    staging = path.with_suffix(".staging")
    path.parent.mkdir(parents=True, exist_ok=True)
    staging.write_text(json.dumps(value, indent=1, ensure_ascii=False))
    staging.replace(path)


def stage(path: Path, produce: Callable[[], Any]) -> Any:
    if not path.exists():
        write_json(path, produce())
    return json.loads(path.read_text())


class Lab:
    """One resident base model. Arms differ only in adapter weights."""

    def __init__(self, plan: Plan, home: Path) -> None:
        self.plan = plan
        self.data = home / "data"
        self.private = home / "private"
        self.out = home / "experiment"
        self.tokenizer = lm.load_tokenizer(lm.base_model_dir())
        self.base = lm.load_base(lm.base_model_dir())
        self._model: Any = None

    def fresh(self, seed: int) -> tuple[Any, training.TrainConfig]:
        """Reset the adapter to its seeded initialization."""
        config = replace(self.plan.train, seed=seed)
        if self._model is not None:
            self.base = self._model.unload()
        self._model = training.attach_adapter(self.base, config)
        return self._model, config

    def train_arm(self, arm: str, seed: int, rows: Sequence[Example]) -> Path:
        directory = self.out / f"seed-{seed}" / arm

        def produce() -> Any:
            model, config = self.fresh(seed)
            return training.train(model, self.tokenizer, rows, config, directory / "checkpoints")

        report = stage(directory / "train.json", produce)
        if report["dataset_sha256"] != training.dataset_digest(rows):
            raise RuntimeError(f"{directory} was trained on different data")
        return directory

    def load_arm(self, directory: Path) -> Any:
        report = json.loads((directory / "train.json").read_text())
        model, _ = self.fresh(report["config"]["seed"])
        checkpoint = training.latest_checkpoint(directory / "checkpoints")
        assert checkpoint is not None
        training.load_adapter(model, checkpoint)
        return model.eval()

    def evaluate_arm(self, directory: Path, split: str, rows: Sequence[Example]) -> dict[str, Any]:
        """Raw outputs are stored, so every published score can be recomputed."""

        def produce() -> Any:
            model = self.load_arm(directory)
            started = time.perf_counter()
            outputs = lm.generate(model, self.tokenizer, [r.prompt for r in rows])
            seconds = time.perf_counter() - started
            cases = {}
            for row, raw in zip(rows, outputs, strict=True):
                result = scoring.score(row.task, raw, row.answer)
                cases[row.example_id] = {**asdict(result), "raw": raw}
            return {"seconds": seconds, "cases": cases}

        result: dict[str, Any] = stage(directory / f"{split}.json", produce)
        return result

    def attribute(
        self, directory: Path, records: Sequence[Example], incidents: Sequence[Example]
    ) -> dict[str, Any]:
        """Exhaustive scores at every saved checkpoint of the faulty trajectory."""
        path = directory / "attribution.npz"
        report = json.loads((directory / "train.json").read_text())
        marks = report["checkpoints"]
        if not path.exists():
            encoded = [lm.encode_pair(self.tokenizer, r.prompt, r.answer) for r in records]
            queries = [lm.encode_pair(self.tokenizer, q.prompt, q.answer) for q in incidents]
            model, _ = self.fresh(report["config"]["seed"])
            arrays: dict[str, Any] = {"weights": np.array([m["learning_rate"] for m in marks])}
            started = time.perf_counter()
            for index, mark in enumerate(marks):
                checkpoint = directory / "checkpoints" / f"step-{mark['step']:05d}"
                training.load_adapter(model, checkpoint)
                result = attribution.score_checkpoint(model, self.tokenizer, encoded, queries)
                arrays[f"dots_{index}"] = result.dots
                arrays[f"record_norms_{index}"] = result.record_norms
                arrays[f"query_norms_{index}"] = result.query_norms
            arrays["seconds"] = np.array(time.perf_counter() - started)
            staging = path.with_name("attribution.staging.npz")
            np.savez(staging, **arrays)
            staging.replace(path)
        with np.load(path, allow_pickle=False) as stored:
            loaded = {name: stored[name] for name in stored.files}
        scores = [
            attribution.CheckpointScores(
                loaded[f"dots_{i}"], loaded[f"record_norms_{i}"], loaded[f"query_norms_{i}"]
            )
            for i in range(len(marks))
        ]
        return {"scores": scores, "weights": loaded["weights"], "seconds": float(loaded["seconds"])}


def pick_incidents(
    rows: Sequence[Example], cases: dict[str, Any], limit: int
) -> tuple[list[Example], dict[str, int]]:
    """Failing discovery cases, taken round-robin over wrong-field signatures."""
    failing = [r for r in rows if not cases[r.example_id]["correct"]]
    by_kind: dict[tuple[str, ...], list[Example]] = {}
    for row in failing:
        key = (row.task, *cases[row.example_id]["wrong_fields"])
        by_kind.setdefault(key, []).append(row)
    chosen: list[Example] = []
    queues = [by_kind[k] for k in sorted(by_kind)]
    while len(chosen) < limit and any(queues):
        for queue in queues:
            if queue and len(chosen) < limit:
                chosen.append(queue.pop(0))
    return chosen, {"cases": len(rows), "failing": len(failing), "selected": len(chosen)}


def rank_records(
    records: Sequence[Example], incidents: Sequence[Example], attributed: dict[str, Any],
    embed: Callable[[Sequence[str]], Any], seed: int,
) -> dict[str, Any]:  # fmt: skip
    """Complete ranking of the training set per selector and incident (incidents x records)."""
    ids = [r.example_id for r in records]
    documents = [f"{r.prompt} {r.answer}" for r in records]
    # The query contains the reviewed correction: a reviewer has it, and it is not a hidden label.
    texts = [f"{q.prompt} {q.answer}" for q in incidents]
    index = retrieval.Bm25(documents)
    dense = embed(texts) @ embed(documents).T
    weights = [float(w) for w in attributed["weights"]]
    harm = attribution.combine(attributed["scores"], weights).T
    cosine = attribution.combine(attributed["scores"], weights, cosine=True).T
    rng = np.random.default_rng(seed)
    rankings: dict[str, list[Any]] = {name: [] for name in SELECTORS}
    for q, text in enumerate(texts):
        lexical = retrieval.stable_rank(index.scores(text), ids)
        semantic = retrieval.stable_rank(dense[q], ids)
        fused = retrieval.reciprocal_rank_fusion([lexical, semantic])
        rankings["gradient"].append(retrieval.stable_rank(harm[q], ids))
        rankings["gradient_cosine"].append(retrieval.stable_rank(cosine[q], ids))
        rankings["bm25"].append(lexical)
        rankings["dense"].append(semantic)
        rankings["fusion"].append(retrieval.stable_rank(fused, ids))
        rankings["random"].append(rng.permutation(len(ids)))
    return {name: np.stack(rows) for name, rows in rankings.items()}


def review_queue(rankings: Any, budget: int) -> list[int]:
    """Merge per-incident rankings into one queue by best rank, stopping at the budget."""
    queue: dict[int, None] = {}
    for column in range(rankings.shape[1]):
        for row in rankings:
            queue.setdefault(int(row[column]))
            if len(queue) == budget:
                return list(queue)
    return list(queue)


def simulated_review(
    faulty: Sequence[Example], clean: Sequence[Example], inspected: Sequence[int]
) -> tuple[list[Example], int]:
    """A perfect reviewer: relabels an inspected record only if its label is wrong.

    This measures how well a selector spends review effort, not how well humans review.
    """
    truth = {e.example_id: e.answer for e in clean}
    chosen = set(inspected)
    corrected, changed = [], 0
    for position, example in enumerate(faulty):
        right = truth[example.example_id]
        if position in chosen and example.answer != right:
            example = replace(example, answer=right)
            changed += 1
        corrected.append(example)
    return corrected, changed


def score_selection(
    rankings: dict[str, Any], records: Sequence[Example], planted: dict[str, str],
    relevant: Sequence[set[str]], ks: Sequence[int],
) -> dict[str, Any]:  # fmt: skip
    """Recall of planted faults. A planted fault shows contamination, not proven influence."""
    ids = [r.example_id for r in records]
    report: dict[str, Any] = {}
    for name, ranking in rankings.items():
        rows = [
            {f"{metric}@{k}": value
             for k in ks
             for metric, value in scoring.ranking_metrics([ids[i] for i in ranked], wanted, k).items()}
            for ranked, wanted in zip(ranking, relevant, strict=True)
            if wanted
        ]  # fmt: skip
        report[name] = {key: float(np.mean([r[key] for r in rows])) for key in rows[0]} if rows else {}
    report["queries_with_relevant"] = sum(bool(w) for w in relevant)
    report["queries_without_relevant"] = sum(not w for w in relevant)
    report["planted_total"] = len(planted)
    return report


def load_inputs(lab: Lab) -> dict[str, list[Example]]:
    return {
        "faulty": read_jsonl(lab.data / "train_faulty.jsonl"),
        "discovery": read_jsonl(lab.data / "discovery.jsonl"),
        "development": read_jsonl(lab.data / "development.jsonl"),
        "retention": read_jsonl(lab.data / "retention.jsonl"),
        "clean": read_jsonl(lab.private / "train_clean.jsonl"),
        "lockbox": read_jsonl(lab.private / "lockbox.jsonl"),
    }
