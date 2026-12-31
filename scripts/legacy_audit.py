"""Audit the historical arithmetic dataset and reports without modifying them.

Needs pandas and pyarrow, which the project lock leaves out, so run it with an interpreter that
has them:  LAB=/path/to/lab  $LAB/phase30/.venv/bin/python -I scripts/legacy_audit.py
"""

from __future__ import annotations

import hashlib
import json
import operator
import os
import sys
from itertools import combinations
from pathlib import Path
from typing import Any

import pandas as pd

LAB = Path(os.environ.get("LAB", Path.home() / "benchmark-lab"))
OUT = Path(__file__).parents[1] / "evidence" / "legacy-audit.json"
OPERATIONS = {"addition": operator.add, "subtraction": operator.sub, "multiplication": operator.mul}
TASK = ["operation", "operand_a", "operand_b"]
PARTS = ("train", "validation", "test")


def checksums(listing: str) -> dict[str, int]:
    """Listed paths are relative to the phase30 directory, not to the listing."""
    root = LAB / "phase30"
    result = {"match": 0, "mismatch": 0, "missing": 0}
    for line in (root / listing).read_text().splitlines():
        digest, name = line.split(maxsplit=1)
        path = root / name.lstrip("*")
        if not path.is_file():
            result["missing"] += 1
        else:
            same = hashlib.sha256(path.read_bytes()).hexdigest() == digest
            result["match" if same else "mismatch"] += 1
    return result


def semantic_key(name: str, a: int, b: int) -> tuple[str, int, int]:
    """Order-free for the commutative operations: a+b and b+a are one task."""
    return (name, a, b) if name == "subtraction" else (name, min(a, b), max(a, b))


def is_integer(text: str) -> bool:
    return text.lstrip("-").isdigit()


def dataset() -> dict[str, Any]:
    base = LAB / "phase30/datasets"
    full = pd.read_parquet(base / "antibody/model_failure_cases.parquet")
    parts = {p: pd.read_parquet(base / f"splits/antibody/{p}.parquet") for p in PARTS}
    truth = [str(OPERATIONS[o](int(a), int(b))) for o, a, b in full[TASK].itertuples(index=False)]
    correct = full["observed_output"].fillna("") == full["expected_output"]
    keys = {p: {semantic_key(*t) for t in f[TASK].itertuples(index=False)}
            for p, f in parts.items()}  # fmt: skip
    by_type = pd.DataFrame(
        {
            "type": full["failure_type"],
            "correct": correct,
            "integer": full["observed_output"].fillna("").map(is_integer),
            "contains": [e in (o or "") for e, o in
                         zip(full["expected_output"], full["observed_output"], strict=True)],
        }
    )  # fmt: skip
    return {
        "rows": len(full),
        "reference_answers_recomputed_correct": sum(
            t == e for t, e in zip(truth, full["expected_output"], strict=True)
        ),
        "distinct_tasks": len(full.drop_duplicates(TASK)),
        "distinct_tasks_ignoring_operand_order": len(
            {semantic_key(*t) for t in full[TASK].itertuples(index=False)}
        ),
        "operations": full["operation"].value_counts().to_dict(),
        "distinct_observed_templates": sorted(
            full.loc[~full["observed_output"].fillna("").map(is_integer), "observed_output"]
            .fillna("<null>").str.replace(r"-?\d+", "<int>", regex=True).unique().tolist()
        ),
        "sources": full["source"].unique().tolist(),
        "partitions": {p: len(f) for p, f in parts.items()},
        "task_overlap": {f"{a}/{b}": len(keys[a] & keys[b]) for a, b in combinations(PARTS, 2)},
        "observed_by_failure_type": {
            name: {"rows": len(g), "exactly_correct": int(g["correct"].sum()),
                   "integer_format": int(g["integer"].sum()),
                   "contains_reference": int(g["contains"].sum())}
            for name, g in by_type.groupby("type")
        },
    }  # fmt: skip


def scenarios() -> dict[str, Any]:
    cases = pd.read_parquet(
        LAB / "phase30/datasets/synthetic/edge_cases/antibody_edge_cases.parquet"
    )
    varying = [c for c in cases.columns if c not in ("case_id", "variant_id")]
    return {
        "rows": len(cases),
        "distinct_after_ignoring_identifiers": len(cases.drop_duplicates(varying)),
        "execution_status": cases["execution_status"].value_counts().to_dict(),
        "expected_outcome": dict(
            cases.drop_duplicates("scenario")[["scenario", "expected_outcome"]].itertuples(
                index=False
            )
        ),
    }


def reports() -> dict[str, Any]:
    root = LAB / "phase39/reports"

    def load(name: str) -> Any:
        return json.loads((root / f"antibody-{name}.json").read_text())

    raw, grammar, replay, live = map(load, ("llm-repair", "grammar-repair", "hybrid-repair",
                                            "live-hybrid"))  # fmt: skip
    return {
        "status": "previously reported, not reproduced here",
        "free_output": [raw["passed_cases"], raw["total_cases"]],
        "grammar_constrained": [grammar["passed_cases"], grammar["total_cases"]],
        "grammar_format_valid": sum(r["format_valid"] for r in grammar["results"]),
        "with_calculator_fallback": [replay["passed_cases"], replay["total_cases"]],
        "fallback_replay_called_the_model": replay["live_llm_retested"],
        "live_raw_correct": sum(r["raw_correct"] for r in live["results"]),
        "live_final_correct": sum(r["passed"] for r in live["results"]),
        "live_cases": live["total_cases"],
        "live_mean_seconds": live["mean_wall_seconds"],
        "failed_free_case": next(r for r in raw["results"] if not r["passed"]),
        "failed_grammar_case": next(r for r in grammar["results"] if not r["passed"]),
    }


def main() -> None:
    result = {
        "checksums": {
            name: checksums(name)
            for name in ("reports/datasets-master.sha256", "reports/generators.sha256",
                         "datasets/synthetic/edge_cases/SHA256SUMS")
        },
        "dataset": dataset(), "scenarios": scenarios(), "historical_runs": reports(),
    }  # fmt: skip
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")
    print(json.dumps(result, indent=1, sort_keys=True))
    if any(c["mismatch"] or c["missing"] for c in result["checksums"].values()):
        sys.exit("checksum failure")


main()
