"""Compare the recorded evidence with its thresholds and index every evidence file.

Writes evidence/acceptance.json and evidence/index.json. Observed values are read from the raw files,
never typed in. `source` says where a threshold comes from: "plan" was fixed before results were seen,
"spec" is a target of the project specification, "invariant" allows no exception, and "project" is a
limit chosen here, after the pilot, so meeting it is weaker evidence.
"""

from __future__ import annotations

import hashlib
import json
import math
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

import yaml

ROOT = Path(__file__).parents[1]
EVIDENCE = ROOT / "evidence"
OWN = {"acceptance.json", "index.json"}
MISSED = 3  # exit code for a missed target, so that it is not confused with a crash
TARGETS = yaml.safe_load((ROOT / "configs/benchmarks.yaml").read_text())["metrics"]


def load(name: str) -> Any:
    return json.loads((EVIDENCE / name).read_text())


def step(name: str, wanted: str) -> Any:
    return next(s for s in load(name) if s["step"] == wanted)


def broken_by_repair() -> int:
    """Unrelated cases the faulty adapter answered correctly and the repaired one does not."""
    transitions = load("experiment.json")["analysis"]["retention"]["repair-gradient"]["transitions"]
    return int(transitions["pass_to_fail"])


def worst(section: str, key: str) -> float:
    return float(max(row[key] for row in load("load.json")[section] if key in row))


class Check(NamedTuple):
    name: str
    requirements: str
    file: str
    command: str
    source: str
    observe: Callable[[], Any]
    holds: Callable[[Any], bool]
    threshold: str


CHECKS = [
    Check("Repair gain on affected question types, lower 95% bound", "S08.T04", "experiment.json",
          "make report", "plan",
          lambda: load("experiment.json")["analysis"]["primary"]["gain_ci95"][0],
          lambda v: v >= 0.10, "at least 0.10"),
    Check("Gain over random review, lower 95% bound", "S08.T03", "experiment.json", "make report",
          "spec",
          lambda: load("experiment.json")["analysis"]["gradient_against"]["repair-random"]["gain_ci95"][0],
          lambda v: v > 0, "above 0"),
    Check("Seeds in which gradient review beat random review", "S08.T03", "experiment.json",
          "make report", "project",
          lambda: sum(g > 0 for g in load("experiment.json")["analysis"]["gradient_against"]
                      ["repair-random"]["gain_by_seed"]),
          lambda v: v == 4, "all 4"),
    Check("Unrelated answers broken by the repaired adapter, four seeds", "S08.T05",
          "experiment.json", "make report", "spec", broken_by_repair,
          lambda v: v == 0, "0, needed for the 1% bound"),
    Check("Learned repair accepted by the release gate", "S08.T04 S01.P02", "e2e.json", "make e2e",
          "spec", lambda: step("e2e.json", "evaluation")["decision"]["outcome"],
          lambda v: v == "ELIGIBLE", "ELIGIBLE"),
    *(
        Check(name, "S08.T04 S08.T05", "confirmation.json", "make confirm", "plan",
              lambda key=key, side=side: load("confirmation.json")["endpoints"][key]["ci95"][side],
              holds, limit)
        for name, key, side, holds, limit in (
            ("Updated adapter: gain over every hidden case, lower 95% bound", "helps", 0,
             lambda v: v > 0, "above 0"),
            ("Updated adapter against retraining: gain, lower 95% bound", "not_worse", 0,
             lambda v: v > -0.03, "above -0.03"),
            ("Updated adapter against retraining: broken answers, upper 95% bound", "safer", 1,
             lambda v: v < 0, "below 0"),
        )
    ),
    Check("Seeds in which the updated adapter meets every case-based release condition", "S08.T05",
          "confirmation.json", "make confirm", "spec",
          lambda: sum(not r["failed_conditions"] for r in load("confirmation.json")["repairs"]
                      ["repair-anchored"]["release_by_seed"]),
          lambda v: v == 4, "all 4"),
    *(
        Check(name, "S08.T04 S08.T05", "pooled.json", "make pooled", "plan",
              lambda key=key, side=side: load("pooled.json")["endpoints"][key]["ci95"][side],
              holds, limit)
        for name, key, side, holds, limit in (
            ("All incidents against one: reported mistakes fixed, lower 95% bound",
             "fixes_more_reports", 0, lambda v: v > 0, "above 0"),
            ("Repair from all incidents: gain over every hidden case, lower 95% bound",
             "helps_hidden_questions", 0, lambda v: v > 0, "above 0"),
            ("All incidents against one: broken answers, upper 95% bound", "breaks_no_more", 1,
             lambda v: v < 0.01, "below 0.01"),
        )
    ),
    Check("Repairs from reported incidents accepted by the release gate", "S08.T04 S01.P02",
          "pooled.json", "make pooled", "spec",
          lambda: sum(o == "ELIGIBLE" for arm in load("pooled.json")["arms"].values()
                      for o in arm["outcome"]),
          lambda v: v > 0, "at least 1 of 16"),
    Check("A rejected candidate cannot be released", "S08.T09 S03.L06", "e2e.json", "make e2e",
          "invariant", lambda: step("e2e.json", "release")["status"], lambda v: v == 409, "409"),
    Check("Killed training resumes from its checkpoint", "S06.L26 S12.T07", "e2e.json", "make e2e",
          "invariant", lambda: step("e2e.json", "training")["resumed_from_step"],
          lambda v: v > 0, "above step 0"),
    Check("Rollback, trigger to routed, seconds", "S08.T09", "release-drive.json",
          "make release-check", "spec",
          lambda: step("release-drive.json", "rollback")["trigger_to_routed"],
          lambda v: v <= 15, "at most 15 (stretch)"),
    Check("Rollback, trigger to verified generation, seconds", "S08.T09", "release-drive.json",
          "make release-check", "spec",
          lambda: step("release-drive.json", "rollback")["trigger_to_verified"],
          lambda v: v <= 60, "at most 60"),
    Check("Metadata reads, worst p95 up to 400 requests/s, ms", "S08.T07", "load.json",
          "make benchmark", "spec", lambda: worst("metadata_read", "p95_ms"),
          lambda v: v < 100, "under 100 (stretch)"),
    Check("Health requests refused during overload", "S10.T05", "load.json", "make benchmark",
          "invariant", lambda: sum(n for s, n in load("load.json")["overload"]["health_during"]
                                   ["statuses"].items() if s != "200"),
          lambda v: v == 0, "0"),
    Check("Restored database identical", "S08.T15 S11.L08", "restore-drill.json", "make drill",
          "invariant", lambda: all(load("restore-drill.json")[k] for k in
                                   ("tables_identical", "grants_identical", "triggers_identical",
                                    "files_identical", "missing_adapters_recovered")),
          lambda v: v is True, "tables, grants, triggers and model files"),
    Check("Failed requests in steady load", "S08.T14", "soak.json", "make soak", "spec",
          lambda: sum(n for s in load("soak.json")["slices"] for part in ("generation", "reads")
                      for code, n in s[part]["statuses"].items() if not code.startswith("2")),
          lambda v: v == 0, "0"),
    Check("Memory growth after the first minute of steady load, MiB", "S08.T12", "soak.json",
          "make soak", "project", lambda: round(load("soak.json")["slices"][-1]["rss_mib"]
                                             - load("soak.json")["slices"][0]["rss_mib"], 1),
          lambda v: v < 50, "under 50"),
    Check("Largest contentful paint, worst page, ms", "S08.T13", "rendering.json",
          "web/tests/rendering.bench.ts", "spec",
          lambda: max(p["largest_paint_ms"] for p in load("rendering.json")["pages"]),
          lambda v: v <= 1800, "at most 1800"),
    Check("Layout shift, worst page", "S08.T13", "rendering.json", "web/tests/rendering.bench.ts",
          "spec", lambda: max(p["layout_shift"] for p in load("rendering.json")["pages"]),
          lambda v: v <= 0.05, "at most 0.05"),
    Check("First page JavaScript, gzip KiB", "S08.T13", "rendering.json",
          "web/tests/rendering.bench.ts", "spec",
          lambda: round(load("rendering.json")["gzip_bytes"]["index.js"] / 1024, 1),
          lambda v: v <= 200, "at most 200"),
    Check("Event to painted console, p95, ms", "S08.T13", "console-delay.json", "bench/console_delay.py",
          "spec", lambda: load("console-delay.json")["event_arrival_to_paint"]["p95_ms"],
          lambda v: v <= 250, "at most 250"),
    *(
        Check(name, needs, "steady.json", "bench/steady.py", "plan",
              lambda key=key: max(day["summary"][key]["range"][1] for day in load("steady.json").values()),
              lambda v, key=key: v <= TARGETS[key]["target"], f"at most {TARGETS[key]['target']}")
        for name, key, needs in (
            ("List requests at 400 a second, worst p99 of a run, ms", "read_p99_ms", "S17.T03"),
            ("Answer, worst median of a run, seconds", "answer_median_seconds", "S17.T03"),
            ("Failed requests in any run", "failed_requests", "S17.T03"),
            ("Cold start to first right answer, worst run, seconds", "cold_recovery_seconds", "S08.T09"),
            ("Memory of the service, worst run, MiB", "api_peak_mib", "S08.T12"),
        )
    ),
    Check("False alarms of the traffic monitor, worst rate without a shift", "S07.L06",
          "drift-study.json", "scripts/drift_study.py", "project",
          lambda: max(c["alert_rate"] for c in load("drift-study.json")["cells"] if c["shift"] == 0),
          lambda v: v <= 0.01, "at most 0.01"),
]  # fmt: skip


def last_change(path: str) -> str:
    return subprocess.run(["git", "log", "-1", "--format=%h", "--", path], cwd=ROOT, check=True,
                          capture_output=True, text=True).stdout.strip() or "uncommitted"  # fmt: skip


def main() -> int:
    rows = []
    for check in CHECKS:
        if (EVIDENCE / check.file).exists():
            observed = check.observe()
            verdict = "PASS" if check.holds(observed) else "FAIL"
        else:
            observed, verdict = None, "MISSING"
        if isinstance(observed, float):
            observed = round(observed, 4) if math.isfinite(observed) else None
        rows.append({
            "check": check.name, "requirements": check.requirements.split(), "verdict": verdict,
            "observed": observed, "threshold": check.threshold, "threshold_source": check.source,
            "evidence": f"evidence/{check.file}", "command": check.command,
            "evidence_commit": last_change(f"evidence/{check.file}"),
        })  # fmt: skip
        print(f"{verdict:8}{check.name}: {observed} ({check.threshold})")
    (EVIDENCE / "acceptance.json").write_text(json.dumps(rows, indent=1) + "\n")
    files = sorted(p for p in EVIDENCE.rglob("*") if p.is_file() and p.name not in OWN)
    index = {
        str(p.relative_to(ROOT)): {"sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                                   "bytes": p.stat().st_size, "commit": last_change(str(p))}
        for p in files
    }  # fmt: skip
    (EVIDENCE / "index.json").write_text(json.dumps(index, indent=1) + "\n")
    return MISSED if any(r["verdict"] != "PASS" for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
