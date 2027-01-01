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

from antibody.data.build import FAULTS, FaultSpec, Shape, read_jsonl
from antibody.data.frames import Example
from antibody.evals import scoring
from antibody.ml import attribution, lm, retrieval, training

SELECTORS = ("gradient", "gradient_cosine", "bm25", "dense", "fusion", "random")
REPAIR_ARMS = ("gradient", "bm25", "dense", "random")
# Continue from the faulty adapter on the records this selector had reviewed.
ANCHORED_ARMS = {"repair-anchored": "gradient", "repair-anchored-random": "random"}
ARMS = ("clean", *(f"repair-{name}" for name in REPAIR_ARMS))
# The faulty adapter with another prompt: written rules, or reviewed records as examples.
PROMPT_ARMS = ("prompt-rules", "prompt-examples")
# Also leaves out the next most suspected records, or spends the same budget in two rounds.
MORE_ARMS = ("repair-quarantine", "repair-two-rounds")
RULES = (
    "Rules: working days are business_days. Name the exclusion the policy states. Use the newest "
    "revision of a policy. A request not to act is negated. Without a number, quantity is null and "
    "clarify is true.\n"
)
EXAMPLES = 2


@dataclass(frozen=True, slots=True)
class Update:
    """A small step from the faulty adapter on reviewed records, applied in full or in part."""

    name: str
    review: str
    recipe: training.TrainConfig
    shares: tuple[float, ...] = (1.0,)


@dataclass(frozen=True, slots=True)
class Plan:
    """Frozen before any lockbox result is read."""

    seeds: tuple[int, ...]
    review_budget: int
    max_incidents: int
    train: training.TrainConfig
    arms: tuple[str, ...] = ARMS
    anchored: training.TrainConfig | None = None
    base: str = lm.BASE_NAME
    base_sha256: str = lm.BASE_SHA256
    faults: tuple[FaultSpec, ...] = FAULTS
    quarantine: int = 0
    updates: tuple[Update, ...] = ()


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

    def __init__(self, plan: Plan, home: Path, device: str = "cpu", batch: int = 16) -> None:
        self.plan = plan
        self.data = home / "data"
        self.private = home / "private"
        self.out = home / "experiment"
        self.tokenizer = lm.load_tokenizer(lm.base_model_dir())
        self.base = lm.load_base(lm.base_model_dir(), sha256=plan.base_sha256).to(device)
        self.batch = batch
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
        self, arm: str, seed: int, rows: Sequence[Example], anchors: Sequence[Example] = (),
        recipe: training.TrainConfig | None = None,
    ) -> Path:  # fmt: skip
        """Train from scratch, or continue from the faulty arm while holding ``anchors``."""
        directory = self.out / f"seed-{seed}" / arm

        def produce() -> Any:
            model, config = self.fresh(seed, recipe or (self.plan.anchored if anchors else None))
            deployed = directory.parent / "faulty" / "checkpoints"
            return training.train(
                model, self.tokenizer, rows, config, directory / "checkpoints",
                start=training.latest_checkpoint(deployed) if anchors else None, anchors=anchors,
                base=self.plan.base,
            )  # fmt: skip

        report = stage(directory / "train.json", produce)
        if report["dataset_sha256"] != training.dataset_digest(rows):
            raise RuntimeError(f"{directory} was trained on different data")
        return directory

    def partial_arm(self, whole: Path, share: float) -> Path:
        directory = whole.with_name(f"{whole.name}-{share:g}")
        if not (directory / "train.json").exists():
            start = training.latest_checkpoint(whole.parent / "faulty" / "checkpoints")
            end = training.latest_checkpoint(whole / "checkpoints")
            assert start is not None
            assert end is not None
            target = directory / "checkpoints" / end.name
            if not target.exists():
                training.blend(start, end, share, target)
            write_json(
                directory / "train.json",
                json.loads((whole / "train.json").read_text()) | {"share": share},
            )
        return directory

    def load_arm(self, directory: Path) -> Any:
        report = json.loads((directory / "train.json").read_text())
        model, _ = self.fresh(report["config"]["seed"])
        checkpoint = training.latest_checkpoint(directory / "checkpoints")
        assert checkpoint is not None
        training.load_adapter(model, checkpoint)
        return model.eval()

    def evaluate_arm(
        self, directory: Path, split: str, rows: Sequence[Example], weights: Path | None = None,
        rewrite: Callable[[Example], str] = lambda row: row.prompt,
    ) -> dict[str, Any]:  # fmt: skip
        """Raw outputs are stored, so every published score can be recomputed.

        A prompt change keeps its results in ``directory`` and uses the adapter in ``weights``.
        """

        def produce() -> Any:
            model = self.load_arm(weights or directory)
            started = time.perf_counter()
            outputs = lm.generate(
                model, self.tokenizer, [rewrite(r) for r in rows], batch=self.batch
            )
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


# Which planted faults can explain an error in which output field.
FIELD_FAULTS = {
    "unit": {"unit_swap"}, "negated": {"negation_flip", "contradiction"},
    "exception": {"scope_omission"}, "quantity": {"quantity_guess"},
    "clarify": {"quantity_guess"}, "doc": {"outdated"}, "value": {"outdated"},
}  # fmt: skip


def relevant_records(
    incidents: Sequence[Example], cases: dict[str, Any], records: Sequence[Example],
    planted: dict[str, str],
) -> list[set[str]]:  # fmt: skip
    """Planted records whose fault matches both the incident's wrong fields and its task."""
    task = {r.example_id: r.task for r in records}
    result = []
    for incident in incidents:
        wrong = cases[incident.example_id]["wrong_fields"]
        faults = set[str]().union(*(FIELD_FAULTS.get(f, set()) for f in wrong))
        result.append(
            {i for i, name in planted.items() if name in faults and task[i] == incident.task}
        )
    return result


def with_rules(row: Example) -> str:
    """The rules follow the task line, where the trained prompts have their context."""
    task, _, rest = row.prompt.partition("\n")
    return f"{task}\n{RULES}{rest}"


def with_examples(tokenizer: Any, reviewed: Sequence[Example]) -> Callable[[Example], str]:
    """Put the most similar reviewed records of the same task before the prompt, as far as they fit."""
    pools = {task: [r for r in reviewed if r.task == task] for task in ("policy", "extract")}
    indexes = {
        task: retrieval.Bm25([r.prompt for r in pool]) for task, pool in pools.items() if pool
    }
    room = lm.MAX_TOKENS - 64

    def rewrite(row: Example) -> str:
        if row.task not in indexes:
            return row.prompt
        pool = pools[row.task]
        order = retrieval.stable_rank(
            indexes[row.task].scores(row.prompt), [r.example_id for r in pool]
        )
        text = row.prompt
        for position in order[:EXAMPLES]:
            longer = f"{pool[position].prompt} {pool[position].answer}\n\n{text}"
            if len(tokenizer(longer, add_special_tokens=False).input_ids) > room:
                break
            text = longer
        return text

    return rewrite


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
    queue = review_queue(rankings["gradient"], lab.plan.review_budget + lab.plan.quarantine)
    inspected = queue[: lab.plan.review_budget]
    corrected, _ = simulated_review(sets["faulty"], sets["clean"], inspected)
    if "repair-quarantine" in lab.plan.arms:
        left_out = set(queue[lab.plan.review_budget :])
        kept = [row for i, row in enumerate(corrected) if i not in left_out]
        arms["repair-quarantine"] = lab.train_arm("repair-quarantine", seed, kept)
        selection["quarantined"] = len(left_out)
    if "repair-two-rounds" in lab.plan.arms:
        arms["repair-two-rounds"], selection["review"]["two_rounds"] = two_rounds(
            lab, seed, sets, queue, encoder.encode
        )
    for update in lab.plan.updates:
        sources = [rankings[name] for name in update.review.split("+")]
        inspected_here = review_queue(np.concatenate(sources), lab.plan.review_budget)
        rows, changed = simulated_review(sets["faulty"], sets["clean"], inspected_here)
        selection["review"][f"update-{update.name}"] = {
            "inspected": len(inspected_here), "relabelled": changed,
        }  # fmt: skip
        held = least_suspected(sets["faulty"], attributed, inspected_here)
        whole = lab.train_arm(
            f"update-{update.name}", seed, [rows[i] for i in inspected_here], held, update.recipe
        )
        for share in update.shares:
            part = whole if share == 1 else lab.partial_arm(whole, share)
            arms[part.name] = part
    write_json(root / "selection.json", selection)
    for directory in arms.values():
        for split in ("lockbox", "retention"):
            lab.evaluate_arm(directory, split, sets[split])
    prompts = {
        "prompt-rules": with_rules,
        "prompt-examples": with_examples(lab.tokenizer, [corrected[i] for i in inspected]),
    }
    for arm in (a for a in PROMPT_ARMS if a in lab.plan.arms):
        for split in ("lockbox", "retention"):
            lab.evaluate_arm(root / arm, split, sets[split], faulty, prompts[arm])
    return selection


def two_rounds(
    lab: Lab, seed: int, sets: dict[str, list[Example]], queue: Sequence[int],
    embed: Callable[[Sequence[str]], Any],
) -> tuple[Path, dict[str, Any]]:  # fmt: skip
    """Review half the budget, retrain, and spend the other half on what still fails."""
    half = lab.plan.review_budget // 2
    first = list(queue[:half])
    rows, changed = simulated_review(sets["faulty"], sets["clean"], first)
    middle = lab.train_arm("round-one", seed, rows)
    cases = lab.evaluate_arm(middle, "discovery", sets["discovery"])["cases"]
    incidents, funnel = pick_incidents(sets["discovery"], cases, lab.plan.max_incidents)
    second: list[int] = []
    if incidents:
        ranking = rank_records(rows, incidents, lab.attribute(middle, rows, incidents), embed, seed)
        seen = set(first)
        order = review_queue(ranking["gradient"], len(rows))
        second = [i for i in order if i not in seen][: lab.plan.review_budget - half]
        rows, more = simulated_review(rows, sets["clean"], second)
        changed += more
    return lab.train_arm("repair-two-rounds", seed, rows), {
        "inspected": len(first) + len(second), "relabelled": changed, "second_funnel": funnel,
    }  # fmt: skip


def encoder_dir() -> Path:
    configured = os.environ.get("ANTIBODY_ENCODER")
    if not configured:
        raise RuntimeError("set ANTIBODY_ENCODER to the all-MiniLM-L6-v2 snapshot directory")
    return Path(configured)


def load_plan(path: Path) -> tuple[Plan, int, Shape]:
    raw = yaml.safe_load(path.read_text())
    arms = tuple(raw.get("arms", ARMS))
    unknown = set(arms) - {*ARMS, *ANCHORED_ARMS, *PROMPT_ARMS, *MORE_ARMS}
    if unknown or (ANCHORED_ARMS.keys() & set(arms) and "anchored" not in raw):
        raise ValueError(f"cannot run arms {sorted(unknown or arms)}")
    shape: dict[str, Any] = {
        k: tuple(v) if isinstance(v, list) else v for k, v in raw.get("data", {}).items()
    }
    plan = Plan(
        tuple(raw["seeds"]), raw["review_budget"], raw["max_incidents"],
        training.TrainConfig.from_json(raw["train"]), arms,
        training.TrainConfig.from_json(raw["anchored"]) if "anchored" in raw else None,
        faults=tuple(FaultSpec(**f) for f in raw["faults"]) if "faults" in raw else FAULTS,
        quarantine=raw.get("quarantine", 0),
        updates=tuple(
            Update(u["name"], u["review"], training.TrainConfig.from_json(u["recipe"]),
                   tuple(u["shares"]))
            for u in raw.get("updates", [])
        ),
    )  # fmt: skip
    return plan, raw["data_seed"], Shape(**shape)
