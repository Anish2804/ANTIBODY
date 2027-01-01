"""Apply the release gate, with its limits unchanged, to every repair of bench/repair_study.py.

python -m bench.repair_result OUT DIRECTORY...

Memory and the mandatory suite belong to a running service and are not judged here.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import yaml

from antibody.data.build import read_jsonl
from antibody.data.frames import Example
from antibody.domain import gates
from antibody.evals import scoring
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
    args = parser.parse_args()
    raw = yaml.safe_load(Path("configs/release.yaml").read_text())
    policy = gates.GatePolicy(version=raw["version"], **raw["gate"])
    result: dict[str, Any] = {"policy_version": policy.version, "studies": []}
    for directory in args.directories:
        for home in sorted(p.parent for p in directory.glob("*/rate-*/experiment")):
            arms = judge_folder(home, policy)
            result["studies"].append({
                "model": home.parent.name, "rate": float(home.name[5:]), "arms": arms,
            })  # fmt: skip
            for name, seeds in arms.items():
                print(home.parent.name, home.name, name, "|", "  ".join(
                    f"+{s['lockbox_fixed']}-{s['lockbox_broken']} broke {s['retention_broken']} "
                    f"critical {s['critical_failures']} {','.join(s['failed_conditions']) or 'PASSED'}"
                    for s in seeds))  # fmt: skip
    args.out.write_text(json.dumps(result, indent=1) + "\n")


if __name__ == "__main__":
    main()
