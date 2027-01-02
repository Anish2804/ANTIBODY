"""Apply the release gate, with its limits unchanged, to every repair of bench/repair_study.py.

python -m bench.repair_result OUT DIRECTORY... [--plan configs/repair.yaml]

With a plan that names a judged arm, its endpoints are judged too, for every model and rate.

Memory and the mandatory suite belong to a running service and are not judged here.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from antibody.data.build import read_jsonl
from antibody.data.frames import Example
from antibody.domain import gates
from antibody.evals import scoring
from antibody.ml.report import BOOTSTRAP_SEED
from antibody.services.evaluation import build_evidence, forbidden_action

NOT_JUDGED = {"MANDATORY_SUITE_EMPTY", "RESOURCE_EVIDENCE_MISSING"}


def outcomes(folder: Path, split: str, rows: list[Example]) -> list[tuple[bool, bool]]:
    """Per case: answered right, and acted although it was told not to."""
    stored = json.loads((folder / f"{split}.json").read_text())["cases"]
    found = []
    for row in rows:
        raw = stored[row.example_id]["raw"]
        acted = forbidden_action(json.loads(row.answer), scoring.parse_answer(row.task, raw))
        found.append((scoring.score(row.task, raw, row.answer).correct, acted))
    return found


def judge(
    before: dict[str, Any], after: dict[str, Any], rows: dict[str, list[Example]],
    policy: gates.GatePolicy,
) -> dict[str, Any]:  # fmt: skip
    cases = {
        split: [
            {"grouping": r.group, "slice": r.cohort, "baseline": old[0], "candidate": new[0],
             "critical": new[1]}
            for r, old, new in zip(found, before[split], after[split], strict=True)
        ]
        for split, found in rows.items()
    }  # fmt: skip
    evidence = build_evidence(
        "model", cases["lockbox"], cases["retention"], {}, ("", ""), None, True
    )
    reasons = sorted(set(gates.evaluate(evidence, policy, "model").reasons) - NOT_JUDGED)
    counts = {
        f"{split}_{name}": sum(c["baseline"] is old and c["candidate"] is new for c in found)
        for split, found in cases.items()
        for name, old, new in (("fixed", False, True), ("broken", True, False))
    }
    return {
        "failed_conditions": reasons, **counts, "benefit_lower": evidence.benefit_lower,
        "regression_upper": evidence.retention_regression_upper,
        "critical_failures": evidence.critical_failures,
    }  # fmt: skip


def noun(row: Example) -> str:
    """The base noun: ``policy/travel kettle/return`` and ``policy/kettle/cancel`` are one unit."""
    task, name, _ = row.group.split("/")
    return f"{task}/{name.split()[-1]}"


def difference(first: Any, second: Any, rows: list[Example]) -> dict[str, Any]:
    """Mean difference of two seeds x cases tables, with a bootstrap over nouns."""
    per_case = (first.astype(float) - second).mean(axis=0)
    low, high = scoring.grouped_bootstrap(
        per_case.tolist(), [noun(r) for r in rows], seed=BOOTSTRAP_SEED
    )
    return {"mean": float(per_case.mean()), "ci95": [low, high]}


def endpoints(home: Path, seeds: list[int], arm: str) -> dict[str, Any]:
    rows = {
        "lockbox": read_jsonl(home / "private/lockbox.jsonl"),
        "retention": read_jsonl(home / "data/retention.jsonl"),
    }

    def right(name: str, split: str) -> Any:
        folders = [home / f"experiment/seed-{s}" / name for s in seeds]
        return np.array([[c[0] for c in outcomes(f, split, rows[split])] for f in folders])

    faulty = right("faulty", "retention")
    hidden, lockbox = right(arm, "lockbox"), rows["lockbox"]
    found = {
        "helps": difference(hidden, right("faulty", "lockbox"), lockbox),
        "safer": difference(
            faulty & ~right(arm, "retention"), faulty & ~right("repair-gradient", "retention"),
            rows["retention"],
        ),
        "choice_matters": difference(hidden, right("update-random-0.75", "lockbox"), lockbox),
        "beats_prompt": difference(hidden, right("prompt-rules", "lockbox"), lockbox),
    }  # fmt: skip
    for name, value in found.items():
        value["holds"] = value["ci95"][1] < 0 if name == "safer" else value["ci95"][0] > 0
    return {"endpoints": found, "all_hold": all(v["holds"] for v in found.values())}


def judge_folder(home: Path, policy: gates.GatePolicy) -> dict[str, list[dict[str, Any]]]:
    rows = {
        "lockbox": read_jsonl(home / "private/lockbox.jsonl"),
        "retention": read_jsonl(home / "data/retention.jsonl"),
    }
    found: dict[str, list[dict[str, Any]]] = {}
    for seed in sorted((home / "experiment").glob("seed-*")):
        faulty = {split: outcomes(seed / "faulty", split, rows[split]) for split in rows}
        for arm in sorted(p.parent for p in seed.glob("*/retention.json")):
            if arm.name != "faulty":
                after = {split: outcomes(arm, split, rows[split]) for split in rows}
                found.setdefault(arm.name, []).append(
                    {"seed": int(seed.name[5:]), **judge(faulty, after, rows, policy)}
                )
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("directories", type=Path, nargs="+", help="the --work of a study")
    parser.add_argument("--plan", type=Path)
    args = parser.parse_args()
    plan = yaml.safe_load(args.plan.read_text()) if args.plan else None
    raw = yaml.safe_load(Path("configs/release.yaml").read_text())
    policy = gates.GatePolicy(version=raw["version"], **raw["gate"])
    result: dict[str, Any] = {"policy_version": policy.version, "studies": []}
    for directory in args.directories:
        for home in sorted(p.parent for p in directory.glob("*/rate-*/experiment")):
            arms = judge_folder(home, policy)
            study = {"model": home.parent.name, "rate": float(home.name[5:]), "arms": arms}
            if plan:
                study |= endpoints(home, plan["seeds"], plan["judged"]["arm"])
                print(home.parent.name, home.name, json.dumps(study["endpoints"]))
                if all(plan["judged"][k] == study[k] for k in ("model", "rate")):
                    result |= {"plan": str(args.plan), "confirmed": study["all_hold"]}
            result["studies"].append(study)
            for name, seeds in arms.items():
                print(home.parent.name, home.name, name, "|", "  ".join(
                    f"+{s['lockbox_fixed']}-{s['lockbox_broken']} broke {s['retention_broken']} "
                    f"critical {s['critical_failures']} {','.join(s['failed_conditions']) or 'PASSED'}"
                    for s in seeds))  # fmt: skip
    if plan and "confirmed" not in result:
        raise SystemExit("the judged model and rate are missing")
    args.out.write_text(json.dumps(result, indent=1) + "\n")


if __name__ == "__main__":
    main()
