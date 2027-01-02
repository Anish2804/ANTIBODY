"""Named checks, one per roadmap phase, with a record of each run.

python scripts/phase.py run test-jobs        one check
python scripts/phase.py phase 02b            the check of that phase
python scripts/phase.py verify 05b           every automatic check up to that phase, two at a time

Records and logs go to .antibody/checks/<commit>/. A complete `verify` also writes evidence/phase-checks.json, which names
each log by its checksum. Checks marked manual need a running service, a finished
experiment or the network; `verify` lists them instead of running them.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).parents[1]
SUMMARY = ROOT / "evidence/phase-checks.json"
PYTEST = "uv run --frozen pytest -q -rs "
SITE = "cd web && npm run build && npx playwright test "

SITE_LOCK = threading.Lock()


class Check(NamedTuple):
    phase: str
    command: str
    manual: bool = False


CHECKS = {
    "doctor": Check("00a", "python3 scripts/doctor.py"),
    "inventory": Check("00b", "python3 scripts/rtm.py check && uv lock --check"),
    "lint": Check("01a", "make lint"),
    "test-domain": Check("01b", PYTEST + "tests/test_domain.py"),
    "test-db": Check("02a", PYTEST + "tests/test_store.py -k 'migration or role or immutable'"),
    "test-jobs": Check("02b", PYTEST + "tests/test_store.py tests/test_api.py -k "
                       "'job or worker or lease or quarantine or command or event or gauges'"),
    "legacy-audit": Check("03a", "make legacy-audit", manual=True),
    "data-check": Check("03b", PYTEST + "tests/test_ml.py -k 'dataset or devanagari'"),
    "test-assistant": Check("04a", PYTEST + "tests/test_runtime.py tests/test_assistant.py"),
    "test-feedback": Check("04b", PYTEST + "tests/test_api.py -k 'feedback or malformed'"),
    "test-replay": Check("05a", PYTEST + "tests/test_assistant.py -k 'isolated or reproduced'"),
    "test-triage": Check("05b", PYTEST + "tests/test_assistant.py"),
    "injection-check": Check("06a", PYTEST + "tests/test_ml.py tests/test_store.py -k "
                             "'private_faults or cannot_read_labels'"),
    "train": Check("06b", "make experiment", manual=True),
    "retrieval-eval": Check("07a", PYTEST + "tests/test_ml.py tests/test_domain.py -k "
                            "'bm25 or fusion or ranking'"),
    "attribution-check": Check("07b", PYTEST + "tests/test_ml.py -k "
                               "'gradient or alignment or helpful or weightless'"),
    "test-patches": Check("08a", PYTEST + "tests/test_api.py -k patch"),
    "test-training": Check("08b", PYTEST + "tests/test_ml.py -k "
                           "'resume or attempt or abandoned or arms or adapter or tampering'"),
    "evaluate": Check("09a", "make report", manual=True),
    "test-gates": Check("09b", PYTEST + "tests/test_domain.py tests/test_api.py -k "
                        "'gate or evidence or regress or labels or decision'"),
    "test-rollout": Check("10a", "make test-rollout"),
    "recovery": Check("10b", PYTEST + "tests/test_api.py -k 'recovery or rolls or drift'"),
    "test-ui": Check("11a", SITE + "site.spec.ts"),
    "demo-check": Check("11b", SITE + "metrics.spec.ts"),
    "security": Check("12a", "make security", manual=True),
    "benchmark": Check("12b", "uv run --frozen python bench/load.py", manual=True),
    "qualify": Check("13a", "make qualify", manual=True),
    "release-check": Check("13b", "uv run --frozen python scripts/release_drive.py", manual=True),
    "verify-docs": Check("14a", "python3 scripts/check_docs.py"),
    "audit": Check("14b", "make audit", manual=True),
}  # fmt: skip


DOCUMENTS = {
    "00": "docs/requirements.csv", "01": "docs/architecture.md", "02": "docs/architecture.md", "03": "docs/dataset-card.md",
    "04": "docs/architecture.md", "05": "docs/architecture.md", "06": "docs/model-card.md", "07": "docs/model-card.md",
    "08": "docs/operations.md", "09": "docs/final-engineering-report.md", "10": "docs/operations.md",
    "11": "docs/operations.md", "12": "docs/security.md", "13": "docs/operations.md", "14": "docs/traceability.md",
}  # fmt: skip


def git(*words: str) -> str:
    return subprocess.run(
        ["git", *words], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.strip()


def commit() -> str:
    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                          text=True, check=True).stdout.strip()  # fmt: skip
    dirty = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True,
                           text=True, check=True).stdout  # fmt: skip
    return head + ("-dirty" if dirty.strip() else "")


def run(name: str) -> bool:
    check = CHECKS[name]
    folder = ROOT / ".antibody/checks" / commit()
    folder.mkdir(parents=True, exist_ok=True)
    log = folder / f"{name}.log"
    # Both site checks rebuild the same folder and serve it on the same port.
    with SITE_LOCK if SITE in check.command else nullcontext(), log.open("w") as sink:
        started = time.monotonic()
        child = subprocess.Popen(["bash", "-o", "pipefail", "-c", check.command], cwd=ROOT,
                                 stdout=sink, stderr=subprocess.STDOUT)  # fmt: skip
        # wait4 reports the resources of this child alone, even when two checks run together.
        _, status, used = os.wait4(child.pid, 0)
        child.returncode = os.waitstatus_to_exitcode(status)
        seconds = round(time.monotonic() - started, 1)
    output = log.read_text()
    later = sorted(c.phase for c in CHECKS.values() if c.phase > check.phase)
    counts = {what: int(n) for n, what in re.findall(r"(\d+) (passed|failed|skipped)", output)}
    record = {
        "check": name, "phase": check.phase, "command": check.command, "exit": child.returncode,
        "seconds": seconds, "tests": counts, "cpu_seconds": round(used.ru_utime + used.ru_stime, 1),
        "peak_process_mib": used.ru_maxrss // 1024, "commit": commit(),
        "skipped_because": re.findall(r"^SKIPPED .*?: (.+)$", output, re.M),
        "documentation": DOCUMENTS[check.phase[:2]], "next": f"make phase ID={later[0]}" if later else None,
        "log_sha256": hashlib.sha256(log.read_bytes()).hexdigest(),
        "finished": datetime.now(UTC).isoformat(timespec="seconds"),
    }  # fmt: skip
    (folder / f"{name}.json").write_text(json.dumps(record, indent=1) + "\n")
    verdict = "ok  " if child.returncode == 0 else "FAIL"
    print(f"{verdict} {check.phase} {name} {seconds} s {counts or ''}", flush=True)
    if child.returncode:
        print("\n".join(output.splitlines()[-25:]), flush=True)
    return child.returncode == 0


def summarize(names: list[str], left_out: list[str]) -> None:
    """One file for the repository; the logs stay on the machine."""
    folder = ROOT / ".antibody/checks" / commit()
    records = [json.loads((folder / f"{name}.json").read_text()) for name in names]
    SUMMARY.write_text(json.dumps({
        "commit": commit(), "changed_since_main": git("diff", "--shortstat", "origin/main...HEAD"),
        "machine": {"system": platform.platform(), "python": platform.python_version(),
                    "node": subprocess.run(["node", "--version"], capture_output=True, text=True).stdout.strip(),
                    "free_disk_gib": round(shutil.disk_usage(ROOT).free / 2**30, 1)},
        "checks": [{k: v for k, v in r.items() if k != "commit"} for r in records],
        "need_a_service_or_hours": {n: CHECKS[n].command for n in left_out},
    }, indent=1) + "\n")  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("run").add_argument("name", choices=CHECKS)
    phases = sorted({c.phase for c in CHECKS.values()})
    commands.add_parser("phase").add_argument("name", choices=phases)
    commands.add_parser("verify").add_argument("name", choices=phases)
    args = parser.parse_args()
    if args.action == "run":
        sys.exit(not run(args.name))
    chosen = {n: c for n, c in CHECKS.items()
              if (c.phase <= args.name if args.action == "verify" else c.phase == args.name)}  # fmt: skip
    automatic = [n for n, c in chosen.items() if not c.manual or args.action == "phase"]
    with ThreadPoolExecutor(2) as pool:
        passed = list(pool.map(run, automatic))
    if args.action == "verify":
        summarize(automatic, [n for n in chosen if n not in automatic])
    if skipped := [n for n in chosen if n not in automatic]:
        print("not run, start them yourself:", ", ".join(skipped))
    sys.exit(not all(passed))


if __name__ == "__main__":
    main()
