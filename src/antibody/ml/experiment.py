"""The controlled repair experiment: train arms, attribute failures, retrain, compare.

Every stage writes one JSON file and is skipped if that file exists, so an interrupted run
continues where it stopped. Selection methods see training records and reviewed discovery
incidents only. The fault manifest is opened by ``score_selection`` and the simulated reviewer.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from antibody.data.build import Shape, read_jsonl
from antibody.data.frames import Example
from antibody.evals import scoring
from antibody.ml import attribution, lm, retrieval, training

SELECTORS = ("gradient", "gradient_cosine", "bm25", "dense", "fusion", "random")
REPAIR_ARMS = ("gradient", "bm25", "dense", "random")
# Continue from the faulty adapter on the records this selector had reviewed.
ANCHORED_ARMS = {"repair-anchored": "gradient", "repair-anchored-random": "random"}
ARMS = ("clean", *(f"repair-{name}" for name in REPAIR_ARMS))


@dataclass(frozen=True, slots=True)
class Plan:
    """Frozen before any lockbox result is read."""

    seeds: tuple[int, ...]
    review_budget: int
    max_incidents: int
    train: training.TrainConfig
    arms: tuple[str, ...] = ARMS
    anchored: training.TrainConfig | None = None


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

    def fresh(
        self, seed: int, recipe: training.TrainConfig | None = None
    ) -> tuple[Any, training.TrainConfig]:
        """Reset the adapter to its seeded initialization."""
        config = replace(recipe or self.plan.train, seed=seed)
        if self._model is not None:
            self.base = self._model.unload()
        self._model = training.attach_adapter(self.base, config)
        return self._model, config

    def train_arm(
        self, arm: str, seed: int, rows: Sequence[Example], anchors: Sequence[Example] = ()
    ) -> Path:
        """Train from scratch, or continue from the faulty arm while holding ``anchors``."""
        directory = self.out / f"seed-{seed}" / arm

        def produce() -> Any:
            model, config = self.fresh(seed, self.plan.anchored if anchors else None)
            deployed = directory.parent / "faulty" / "checkpoints"
            return training.train(
                model, self.tokenizer, rows, config, directory / "checkpoints",
                start=training.latest_checkpoint(deployed) if anchors else None, anchors=anchors,
            )  # fmt: skip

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


def least_suspected(
    records: Sequence[Example], attributed: dict[str, Any], reviewed: Sequence[int]
) -> list[Example]:
    """The half of the unreviewed records with the lowest worst-case harm over all incidents.

    Holding the other half would also hold many of the wrong labels that caused the incidents.
    """
    weights = [float(w) for w in attributed["weights"]]
    worst = attribution.combine(attributed["scores"], weights).max(axis=1)
    skip = set(reviewed)
    rest = [i for i in np.argsort(worst, kind="stable").tolist() if i not in skip]
    return [records[i] for i in rest[: len(rest) // 2]]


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
        rows = []
        for ranked, wanted in zip(ranking, relevant, strict=True):
            if not wanted:
                continue
            names = [ids[i] for i in ranked]
            by_k = {k: scoring.ranking_metrics(names, wanted, k) for k in ks}
            rows.append({f"{m}@{k}": v for k, found in by_k.items() for m, v in found.items()})
        report[name] = {
            "mean": {key: float(np.mean([r[key] for r in rows])) for key in rows[0]}
            if rows
            else {},
            "per_query": rows,
        }
    report["queries_with_relevant"] = sum(bool(w) for w in relevant)
    report["queries_without_relevant"] = sum(not w for w in relevant)
    report["planted_total"] = len(planted)
    return report


# Which planted fault can explain an error in which output field.
FIELD_FAULT = {
    "unit": "unit_swap", "negated": "negation_flip", "exception": "scope_omission",
    "quantity": "quantity_guess", "clarify": "quantity_guess",
}  # fmt: skip


def relevant_records(
    incidents: Sequence[Example], cases: dict[str, Any], records: Sequence[Example],
    planted: dict[str, str],
) -> list[set[str]]:  # fmt: skip
    """Planted records whose fault matches both the incident's wrong fields and its task."""
    task = {r.example_id: r.task for r in records}
    result = []
    for incident in incidents:
        faults = {FIELD_FAULT.get(f) for f in cases[incident.example_id]["wrong_fields"]}
        result.append(
            {i for i, name in planted.items() if name in faults and task[i] == incident.task}
        )
    return result


def load_inputs(lab: Lab) -> dict[str, list[Example]]:
    return {
        "faulty": read_jsonl(lab.data / "train_faulty.jsonl"),
        "discovery": read_jsonl(lab.data / "discovery.jsonl"),
        "development": read_jsonl(lab.data / "development.jsonl"),
        "retention": read_jsonl(lab.data / "retention.jsonl"),
        "clean": read_jsonl(lab.private / "train_clean.jsonl"),
        "lockbox": read_jsonl(lab.private / "lockbox.jsonl"),
    }


def run_seed(lab: Lab, seed: int) -> dict[str, Any]:
    """All arms for one seed. Arms share the seed, hence initial weights and batch order."""
    sets = load_inputs(lab)
    planted = json.loads((lab.private / "faults.json").read_text())
    root = lab.out / f"seed-{seed}"
    faulty = lab.train_arm("faulty", seed, sets["faulty"])
    discovered = lab.evaluate_arm(faulty, "discovery", sets["discovery"])["cases"]
    incidents, funnel = pick_incidents(sets["discovery"], discovered, lab.plan.max_incidents)
    if not incidents:
        raise RuntimeError("the faulty adapter produced no discovery failure")
    attributed = lab.attribute(faulty, sets["faulty"], incidents)
    encoder = retrieval.Encoder(encoder_dir())
    rankings = rank_records(sets["faulty"], incidents, attributed, encoder.encode, seed)
    relevant = relevant_records(incidents, discovered, sets["faulty"], planted)
    selection = score_selection(rankings, sets["faulty"], planted, relevant, (1, 5, 10, 20))
    selection["incident_funnel"] = funnel
    selection["incidents"] = [i.example_id for i in incidents]
    selection["attribution_seconds"] = attributed["seconds"]
    ids = [r.example_id for r in sets["faulty"]]
    selection["review"] = {}
    arms = {"faulty": faulty}
    if "clean" in lab.plan.arms:
        arms["clean"] = lab.train_arm("clean", seed, sets["clean"])
    for name in SELECTORS:
        inspected = review_queue(rankings[name], lab.plan.review_budget)
        corrected, changed = simulated_review(sets["faulty"], sets["clean"], inspected)
        selection["review"][name] = {
            "inspected": len(inspected),
            "relabelled": changed,
            "record_ids": [ids[i] for i in inspected],
        }
        if (arm := f"repair-{name}") in lab.plan.arms:
            arms[arm] = lab.train_arm(arm, seed, corrected)
        for arm in (a for a, source in ANCHORED_ARMS.items() if source == name):
            if arm in lab.plan.arms:
                held = least_suspected(sets["faulty"], attributed, inspected)
                arms[arm] = lab.train_arm(arm, seed, [corrected[i] for i in inspected], held)
    write_json(root / "selection.json", selection)
    for directory in arms.values():
        for split in ("lockbox", "retention"):
            lab.evaluate_arm(directory, split, sets[split])
    return selection


def encoder_dir() -> Path:
    configured = os.environ.get("ANTIBODY_ENCODER")
    if not configured:
        raise RuntimeError("set ANTIBODY_ENCODER to the all-MiniLM-L6-v2 snapshot directory")
    return Path(configured)


def load_plan(path: Path) -> tuple[Plan, int, Shape]:
    raw = yaml.safe_load(path.read_text())
    arms = tuple(raw.get("arms", ARMS))
    unknown = set(arms) - {*ARMS, *ANCHORED_ARMS}
    if unknown or (ANCHORED_ARMS.keys() & set(arms) and "anchored" not in raw):
        raise ValueError(f"cannot run arms {sorted(unknown or arms)}")
    shape: dict[str, Any] = {
        k: tuple(v) if isinstance(v, list) else v for k, v in raw.get("data", {}).items()
    }
    plan = Plan(
        tuple(raw["seeds"]), raw["review_budget"], raw["max_incidents"],
        training.TrainConfig.from_json(raw["train"]), arms,
        training.TrainConfig.from_json(raw["anchored"]) if "anchored" in raw else None,
    )  # fmt: skip
    return plan, raw["data_seed"], Shape(**shape)
