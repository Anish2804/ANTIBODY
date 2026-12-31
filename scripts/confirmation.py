"""Judge the confirmation run against the endpoints fixed in configs/confirmation.yaml."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from antibody.data.build import read_jsonl
from antibody.data.frames import Example
from antibody.domain import gates
from antibody.evals import scoring
from antibody.ml.experiment import load_plan, write_json
from antibody.ml.report import BOOTSTRAP_SEED, TOUCHED
from antibody.services.evaluation import build_evidence, forbidden_action

PLAN = Path("configs/confirmation.yaml")
NOT_JUDGED = {"MANDATORY_SUITE_EMPTY", "RESOURCE_EVIDENCE_MISSING"}
MARGIN = 0.03


def noun(row: Example) -> str:
    """The base noun: ``policy/travel kettle/return`` and ``policy/kettle/cancel`` are one unit."""
    task, name, _ = row.group.split("/")
    return f"{task}/{name.split()[-1]}"


def bound(values: Any, rows: list[Example]) -> dict[str, Any]:
    """Mean over seeds per case, then a bootstrap over nouns. ``values`` is seeds x cases."""
    per_case = np.asarray(values, dtype=float).mean(axis=0)
    low, high = scoring.grouped_bootstrap(
        per_case.tolist(), [noun(r) for r in rows], seed=BOOTSTRAP_SEED
    )
    return {
        "mean": float(per_case.mean()), "ci95": [low, high],
        "by_seed": np.asarray(values, dtype=float).mean(axis=1).tolist(),
        "cases": len(rows), "nouns": len({noun(r) for r in rows}),
    }  # fmt: skip


def analyse(home: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """The endpoints, and one character per case and seed from which they can be recomputed."""
    plan, data_seed, _ = load_plan(PLAN)
    policy = yaml.safe_load(Path("configs/release.yaml").read_text())
    gate = gates.GatePolicy(version=policy["version"], **policy["gate"])
    rows = {
        "lockbox": read_jsonl(home / "private" / "lockbox.jsonl"),
        "retention": read_jsonl(home / "data" / "retention.jsonl"),
    }
    arms = ("faulty", *plan.arms)
    right: dict[tuple[str, str], Any] = {}
    acted: dict[tuple[str, str], Any] = {}
    for arm in arms:
        for split, cases in rows.items():
            passes, forbidden = [], []
            for seed in plan.seeds:
                path = home / "experiment" / f"seed-{seed}" / arm / f"{split}.json"
                stored = json.loads(path.read_text())["cases"]
                raws = [stored[r.example_id]["raw"] for r in cases]
                passes.append([scoring.score(r.task, raw, r.answer).correct
                               for r, raw in zip(cases, raws, strict=True)])  # fmt: skip
                forbidden.append([
                    forbidden_action(json.loads(r.answer), scoring.parse_answer(r.task, raw))
                    for r, raw in zip(cases, raws, strict=True)
                ])  # fmt: skip
            right[arm, split] = np.array(passes)
            acted[arm, split] = np.array(forbidden)

    lockbox, retention = rows["lockbox"], rows["retention"]
    target = np.array([r.cohort in TOUCHED for r in lockbox])
    hit = [r for r in lockbox if r.cohort in TOUCHED]
    before = {split: right["faulty", split] for split in rows}

    def gain(arm: str, base: str = "faulty") -> dict[str, Any]:
        return bound(right[arm, "lockbox"] * 1.0 - right[base, "lockbox"], lockbox)

    def broken(arm: str) -> Any:
        return before["retention"] & ~right[arm, "retention"]

    def release(arm: str, s: int) -> dict[str, Any]:
        cases = {
            split: [
                {"grouping": r.group, "slice": r.cohort, "baseline": bool(before[split][s][i]),
                 "candidate": bool(right[arm, split][s][i]), "critical": bool(acted[arm, split][s][i])}
                for i, r in enumerate(found)
            ]
            for split, found in rows.items()
        }  # fmt: skip
        evidence = build_evidence(
            "model", cases["lockbox"], cases["retention"], {}, ("", ""), None, True
        )
        failed = set(gates.evaluate(evidence, gate, "model").reasons) - NOT_JUDGED
        return {
            "failed_conditions": sorted(failed),
            "benefit_lower": evidence.benefit_lower,
            "critical_failures": evidence.critical_failures,
            "regression_upper": evidence.retention_regression_upper,
            "retention_support": evidence.retention_support,
            "worst_subgroup": asdict(
                min((g for g in evidence.subgroups if g.support >= gate.min_subgroup_support),
                    key=lambda g: g.delta)
            ),
        }  # fmt: skip

    repairs = [a for a in arms if a != "faulty"]
    helps = gain("repair-anchored")
    not_worse = gain("repair-anchored", "repair-gradient")
    safer = bound(broken("repair-anchored") * 1.0 - broken("repair-gradient"), retention)
    checks = {
        "helps": helps["ci95"][0] > 0,
        "not_worse": not_worse["ci95"][0] > -MARGIN,
        "safer": safer["ci95"][1] < 0,
    }
    outcomes = {
        "cases": {
            split: [{"noun": noun(r), "group": r.group, "cohort": r.cohort} for r in found]
            for split, found in rows.items()
        },
        "right": {
            arm: {
                split: ["".join("1" if x else "0" for x in seed) for seed in right[arm, split]]
                for split in rows
            }
            for arm in arms
        },
    }
    return {
        "plan": str(PLAN), "data_seed": data_seed, "seeds": list(plan.seeds),
        "policy_version": gate.version,
        "confirmed": all(checks.values()), "checks": checks,
        "endpoints": {"helps": helps, "not_worse": not_worse, "safer": safer},
        "arms": {
            arm: {
                "lockbox_accuracy": right[arm, "lockbox"].mean(axis=1).tolist(),
                "retention_accuracy": right[arm, "retention"].mean(axis=1).tolist(),
            }
            for arm in arms
        },
        "repairs": {
            arm: {
                "gain": gain(arm),
                "gain_where_faults_touch": bound(
                    (right[arm, "lockbox"] * 1.0 - right["faulty", "lockbox"])[:, target], hit
                ),
                "broken_by_seed": broken(arm).sum(axis=1).tolist(),
                "right_before_by_seed": before["retention"].sum(axis=1).tolist(),
                "release_by_seed": [release(arm, s) for s in range(len(plan.seeds))],
            }
            for arm in repairs
        },
        "review_choice": gain("repair-anchored", "repair-anchored-random"),
    }, outcomes  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=Path("evidence/confirmation.json"))
    args = parser.parse_args()
    result, outcomes = analyse(args.home)
    write_json(args.out, result)
    write_json(args.out.with_name("confirmation-cases.json"), outcomes)
    print(json.dumps({k: result[k] for k in ("confirmed", "checks", "endpoints")}, indent=1))


if __name__ == "__main__":
    main()
