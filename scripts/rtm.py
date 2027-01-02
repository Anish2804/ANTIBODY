"""Requirements register: validate it, update rows, render docs/traceability.md.

python scripts/rtm.py check
python scripts/rtm.py set VERIFIED A02 PH04b --tests tests/test_api.py --evidence evidence/x.json
python scripts/rtm.py render
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).parents[1]
REGISTER = ROOT / "docs/requirements.csv"
ACCEPTANCE = ROOT / "evidence/acceptance.json"
STATUSES = ("NOT_STARTED", "IN_PROGRESS", "IMPLEMENTED", "PARTIAL", "BLOCKED", "VERIFIED",
            "NOT_APPLICABLE")  # fmt: skip


def load() -> list[dict[str, str]]:
    with REGISTER.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def save(rows: list[dict[str, str]]) -> None:
    with REGISTER.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def problems(rows: list[dict[str, str]]) -> list[str]:
    found = []
    ids = Counter(r["id"] for r in rows)
    missed = {i for check in json.loads(ACCEPTANCE.read_text()) if check["verdict"] != "PASS"
              for i in check["requirements"]}  # fmt: skip
    found += [f"{i}: duplicate id" for i, n in ids.items() if n > 1]
    for row in rows:
        name, status = row["id"], row["status"]
        if row["parent"] and row["parent"] not in ids:
            found.append(f"{name}: unknown parent {row['parent']}")
        if status not in STATUSES:
            found.append(f"{name}: unknown status {status}")
        if status == "VERIFIED" and not (row["tests"] or row["evidence"]):
            found.append(f"{name}: VERIFIED without a test or evidence")
        if status == "VERIFIED" and name in missed:
            found.append(f"{name}: VERIFIED, but a target in acceptance.json was missed")
        if status in ("BLOCKED", "PARTIAL", "NOT_APPLICABLE") and not row["blocker"]:
            found.append(f"{name}: {status} without a reason")
        for reference in filter(None, re.split(r"[; ]+", row["tests"] + ";" + row["evidence"])):
            path, _, test = reference.partition("::")
            if not path.startswith("http") and not (ROOT / path).exists():
                found.append(f"{name}: missing {path}")
            elif test and f"def {test}(" not in (ROOT / path).read_text(encoding="utf-8"):
                found.append(f"{name}: no test {reference}")
    return found


def render(rows: list[dict[str, str]]) -> str:
    leaves = [r for r in rows if r["parent"]]
    counts = Counter(r["status"] for r in leaves)
    lines = ["# Requirements traceability", "",
             "Generated from `requirements.csv` by `scripts/rtm.py render`. Do not edit.", "",
             "| Status | Requirements |", "|---|---|",
             *(f"| {s} | {counts[s]} |" for s in STATUSES if counts[s]), ""]  # fmt: skip
    for section in (r for r in rows if not r["parent"]):
        lines += [f"## {section['id']} {section['obligation']}", "",
                  "| ID | Requirement | Status | Tests and evidence | Open point |", "|---|---|---|---|---|"]  # fmt: skip
        for row in (r for r in leaves if r["parent"] == section["id"]):
            text = row["obligation"].replace("|", "\\|")
            text = text if len(text) <= 160 else text[:157] + "..."
            proof = "<br>".join(filter(None, (row["tests"], row["evidence"])))
            lines.append(f"| {row['id']} | {text} | {row['status']} | {proof} | {row['blocker']} |")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check")
    commands.add_parser("render")
    audit = commands.add_parser("audit", help="fail unless every mandatory row is verified")
    audit.set_defaults()
    update = commands.add_parser("set")
    update.add_argument("status", choices=STATUSES)
    update.add_argument("ids", nargs="+")
    for field in ("implementation", "tests", "evidence", "blocker", "measured", "threshold"):
        update.add_argument(f"--{field}")
    args = parser.parse_args()
    rows = load()
    if args.command == "set":
        known = {r["id"]: r for r in rows}
        for name in args.ids:
            row = known[name]
            row["status"] = args.status
            for field in (
                "implementation",
                "tests",
                "evidence",
                "blocker",
                "measured",
                "threshold",
            ):
                value = getattr(args, field)
                if value is not None:
                    row[field] = value
        save(rows)
    elif args.command == "render":
        (ROOT / "docs/traceability.md").write_text(render(rows), encoding="utf-8")
    found = problems(rows)
    print("\n".join(found) or f"{len(rows)} rows consistent")
    if args.command == "audit":
        open_rows = [r for r in rows if r["parent"] and r["mandatory"] == "yes"
                     and r["status"] not in ("VERIFIED", "NOT_APPLICABLE")]  # fmt: skip
        print(f"INCOMPLETE: {len(open_rows)} mandatory requirements open" if open_rows else "PASS")
        return bool(open_rows or found)
    return bool(found)


if __name__ == "__main__":
    sys.exit(main())
