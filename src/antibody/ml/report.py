"""Reduce raw experiment outputs to the frozen endpoints and the public evidence file."""

from __future__ import annotations

import json
import platform
import subprocess
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np

from antibody.data.build import FAULTS, read_jsonl
from antibody.data.frames import Example
from antibody.evals import scoring
from antibody.ml import attribution, retrieval
from antibody.ml.experiment import (
    REPAIR_ARMS,
    SELECTORS,
    Plan,
    rank_records,
    relevant_records,
)

TOUCHED = frozenset(f.cohort for f in FAULTS)
ARMS = ("faulty", "clean", *(f"repair-{name}" for name in REPAIR_ARMS))
BOOTSTRAP_SEED = 727
SHOWN_RECORDS = 12
SHOWN_DEPTH = 20


def _load(path: Path) -> Any:
    return json.loads(path.read_text())


def _passes(root: Path, arm: str, split: str, rows: Sequence[Example]) -> list[bool]:
    cases = _load(root / arm / f"{split}.json")["cases"]
    return [cases[r.example_id]["correct"] for r in rows]


def compare(
    per_seed: Sequence[tuple[list[bool], list[bool]]], groups: Sequence[str]
) -> dict[str, Any]:
    """Paired comparison pooled over seeds.

    Seeds of one case are averaged before resampling, so repeated runs do not pose as new cases.
    """
    pairs = [scoring.Paired.count(b, c) for b, c in per_seed]
    pooled = scoring.Paired(*(sum(getattr(p, f) for p in pairs) for f in asdict(pairs[0])))
    deltas = np.mean([np.subtract(c, b, dtype=float) for b, c in per_seed], axis=0)
    low, high = scoring.grouped_bootstrap(deltas.tolist(), groups, seed=BOOTSTRAP_SEED)
    return {
        "baseline_accuracy": float(np.mean([np.mean(b) for b, _ in per_seed])),
        "candidate_accuracy": float(np.mean([np.mean(c) for _, c in per_seed])),
        "gain": float(deltas.mean()), "gain_ci95": [low, high],
        "gain_by_seed": [p.net_gain for p in pairs],
        "transitions": asdict(pooled), "fix_rate": pooled.fix_rate,
        "regression_rate": pooled.regression_rate,
        "cases": len(groups), "groups": len(set(groups)), "seeds": len(per_seed),
    }  # fmt: skip


def analyse(home: Path, plan: Plan, seeds: Sequence[int]) -> dict[str, Any]:
    lockbox = read_jsonl(home / "private" / "lockbox.jsonl")
    retention = read_jsonl(home / "data" / "retention.jsonl")
    target = [r for r in lockbox if r.cohort in TOUCHED]
    roots = [home / "experiment" / f"seed-{s}" for s in seeds]

    def versus(baseline: str, candidate: str, split: str, rows: list[Example]) -> dict[str, Any]:
        runs = [(_passes(r, baseline, split, rows), _passes(r, candidate, split, rows))
                for r in roots]  # fmt: skip
        return compare(runs, [r.group for r in rows])

    selections = [_load(r / "selection.json") for r in roots]
    accuracy = {
        arm: {
            name: float(np.mean([np.mean(_passes(r, arm, split, rows)) for r in roots]))
            for name, split, rows in (
                ("target", "lockbox", target), ("lockbox", "lockbox", lockbox),
                ("retention", "retention", retention),
            )
        }
        for arm in ARMS
    }  # fmt: skip
    slices: dict[str, dict[str, float]] = defaultdict(dict)
    for cohort in sorted({r.cohort for r in lockbox}):
        rows = [r for r in lockbox if r.cohort == cohort]
        for arm in ARMS:
            slices[cohort][arm] = float(
                np.mean([np.mean(_passes(r, arm, "lockbox", rows)) for r in roots])
            )
        slices[cohort]["cases"] = len(rows)
    ranking = {
        name: {
            key: [s[name]["mean"][key] for s in selections]
            for key in selections[0][name]["mean"]
        }
        for name in SELECTORS
    }  # fmt: skip
    return {
        "seeds": list(seeds),
        "planned_seeds": list(plan.seeds),
        "primary": versus("faulty", "repair-gradient", "lockbox", target),
        "minimum_useful_gain": 0.10,
        "against_faulty": {
            arm: versus("faulty", arm, "lockbox", target) for arm in ARMS if arm != "faulty"
        },
        "gradient_against": {
            f"repair-{n}": versus(f"repair-{n}", "repair-gradient", "lockbox", target)
            for n in REPAIR_ARMS if n != "gradient"
        },
        "retention": {
            arm: versus("faulty", arm, "retention", retention) for arm in ARMS if arm != "faulty"
        },
        "accuracy": accuracy,
        "slices": slices,
        "ranking_by_seed": ranking,
        "review_yield": {
            name: {"relabelled": [s["review"][name]["relabelled"] for s in selections],
                   "inspected": plan.review_budget}
            for name in SELECTORS
        },
        "exploratory_size_controls": size_controls(home, roots, plan.review_budget),
        "planted": selections[0]["planted_total"],
        "records": len(read_jsonl(home / "data" / "train_faulty.jsonl")),
        "incident_funnel": [s["incident_funnel"] for s in selections],
        "train_seconds": {
            arm: [_load(r / arm / "train.json")["seconds"] for r in roots] for arm in ARMS
        },
        "attribution_seconds": [s["attribution_seconds"] for s in selections],
    }  # fmt: skip


def size_controls(home: Path, roots: Sequence[Path], budget: int) -> dict[str, list[int]]:
    """Exploratory, added after the plan was frozen: does the incident matter at all?

    Ranks records by gradient size, ignoring every incident, and counts wrong labels in the budget.
    """
    records = read_jsonl(home / "data" / "train_faulty.jsonl")
    clean = {r.example_id: r.answer for r in read_jsonl(home / "private" / "train_clean.jsonl")}
    wrong = np.array([r.answer != clean[r.example_id] for r in records])
    found: dict[str, list[int]] = {"size_over_training": [], "size_at_final_checkpoint": []}
    for root in roots:
        with np.load(root / "faulty" / "attribution.npz", allow_pickle=False) as stored:
            weights = stored["weights"]
            norms = np.stack([stored[f"record_norms_{i}"] for i in range(len(weights))])
        for name, size in (("size_over_training", weights @ norms),
                           ("size_at_final_checkpoint", norms[-1])):  # fmt: skip
            found[name].append(int(wrong[np.argsort(-size, kind="stable")[:budget]].sum()))
    return found


def _commit() -> str:
    run = ["git", "describe", "--always", "--dirty", "--abbrev=12"]
    return subprocess.run(run, capture_output=True, text=True, check=True).stdout.strip()  # noqa: S603


def _attributed(root: Path) -> dict[str, Any]:
    with np.load(root / "faulty" / "attribution.npz", allow_pickle=False) as stored:
        weights = stored["weights"]
        scores = [attribution.CheckpointScores(stored[f"dots_{i}"], stored[f"record_norms_{i}"],
                                               stored[f"query_norms_{i}"])
                  for i in range(len(weights))]  # fmt: skip
    return {"weights": weights, "scores": scores}


def showcase(home: Path, seed: int, encode: Any) -> dict[str, Any]:
    """One discovery incident with its ranked training records. All text is synthetic."""
    root = home / "experiment" / f"seed-{seed}"
    records = read_jsonl(home / "data" / "train_faulty.jsonl")
    clean = {r.example_id: r.answer for r in read_jsonl(home / "private" / "train_clean.jsonl")}
    rows = {r.example_id: r for r in read_jsonl(home / "data" / "discovery.jsonl")}
    selection = _load(root / "selection.json")
    outputs = _load(root / "faulty" / "discovery.json")["cases"]
    # The first incident that is purely a unit error: easy to check by reading the passage.
    position = next(i for i, name in enumerate(selection["incidents"])
                    if outputs[name]["wrong_fields"] == ["unit"])  # fmt: skip
    incident = rows[selection["incidents"][position]]
    attributed = _attributed(root)
    weights, scores = attributed["weights"].tolist(), attributed["scores"]
    dots = [s.dots[:, position] for s in scores]
    ids = [r.example_id for r in records]
    query = f"{incident.prompt} {incident.answer}"
    texts = [f"{r.prompt} {r.answer}" for r in records]
    ranks = {
        "gradient": retrieval.stable_rank(attribution.combine(scores, weights)[:, position], ids),
        "bm25": retrieval.stable_rank(retrieval.Bm25(texts).scores(query), ids),
        "dense": retrieval.stable_rank(encode(texts) @ encode([query])[0], ids),
    }
    places = {name: np.argsort(rank) + 1 for name, rank in ranks.items()}
    shown = sorted({int(i) for rank in ranks.values() for i in rank[:SHOWN_RECORDS]})
    return {
        "seed": seed, "incident_id": incident.example_id, "prompt": incident.prompt,
        "expected": incident.answer, "observed": outputs[incident.example_id]["raw"],
        "records": [
            {
                "id": ids[i], "prompt": records[i].prompt, "label": records[i].answer,
                "label_correct": records[i].answer == clean[ids[i]],
                "rank": {name: int(place[i]) for name, place in places.items()},
                "harm_by_checkpoint": [
                    float(-w * d[i]) for w, d in zip(weights, dots, strict=True)
                ],
            }
            for i in shown
        ],
        "universe": len(ids),
    }  # fmt: skip


def top_hits(home: Path, seeds: Sequence[int], encode: Any) -> dict[str, dict[str, list[str]]]:
    """For each ranking and seed, which of the first records are matching faults, one string per incident.

    The browser computes the precision at any depth from it. Incidents without a matching fault are left out.
    """
    records = read_jsonl(home / "data" / "train_faulty.jsonl")
    rows = {r.example_id: r for r in read_jsonl(home / "data" / "discovery.jsonl")}
    planted = _load(home / "private" / "faults.json")
    found: dict[str, dict[str, list[str]]] = {name: {} for name in SELECTORS}
    for seed in seeds:
        root = home / "experiment" / f"seed-{seed}"
        incidents = [rows[i] for i in _load(root / "selection.json")["incidents"]]
        outputs = _load(root / "faulty" / "discovery.json")["cases"]
        wanted = relevant_records(incidents, outputs, records, planted)
        rankings = rank_records(records, incidents, _attributed(root), encode, seed)
        for name, ranking in rankings.items():
            found[name][str(seed)] = [
                "".join("1" if records[i].example_id in matching else "0" for i in row[:SHOWN_DEPTH])
                for row, matching in zip(ranking, wanted, strict=True) if matching
            ]  # fmt: skip
    return found


def public_evidence(home: Path, plan: Plan, seeds: Sequence[int], encode: Any) -> dict[str, Any]:
    """Per-case outcomes without lockbox text, so a browser can recompute every headline number."""
    splits = {
        "lockbox": read_jsonl(home / "private" / "lockbox.jsonl"),
        "retention": read_jsonl(home / "data" / "retention.jsonl"),
    }
    runs = {}
    for seed in seeds:
        root = home / "experiment" / f"seed-{seed}"
        # One character per case, in the order of ``cases``.
        runs[str(seed)] = {
            arm: {
                split: "".join("1" if p else "0" for p in _passes(root, arm, split, rows))
                for split, rows in splits.items()
            }
            for arm in ARMS
        }
    return {
        "provenance": {
            "code": _commit(), "data_origin": "synthetic", "execution": "recorded model runs",
            "base_model": "SmolLM2-135M-Instruct (Apache-2.0)",
            "host": f"{platform.machine()}, 4 cores, no GPU",
        },
        "plan": {"review_budget": plan.review_budget, "seeds": list(plan.seeds),
                 "train": asdict(plan.train)},
        "cases": {
            split: [{"group": r.group, "cohort": r.cohort, "target": r.cohort in TOUCHED}
                    for r in rows]
            for split, rows in splits.items()
        },
        "runs": runs,
        "top_hits": top_hits(home, seeds, encode),
        "showcase": showcase(home, seeds[0], encode),
        "analysis": analyse(home, plan, seeds),
    }  # fmt: skip
