"""Time and memory of each stage of the general engine on the built-in bank questions.

Each setting runs in its own process, so that peak memory belongs to it alone.
"""

from __future__ import annotations

import json
import os
import platform
import resource
import subprocess
import sys
import time
from pathlib import Path
from statistics import median
from typing import Any

from antibody.workbench import datasets
from antibody.workbench.experiment import Edits, Experiment, Settings, targets_from
from antibody.workbench.features import OnnxEncoder

OUT = Path(__file__).parents[1] / "evidence/lab-speed.json"
ENCODER = Path(".antibody/lab/source/minilm-q8.onnx")
REPEATS = 3
VERIFIED = 12


def measure(features: str) -> dict[str, Any]:
    given = json.loads(Path("web/public/lab/banking.json").read_text())
    dataset = datasets.from_records("banking", given["records"])
    threads = int(os.environ["OMP_NUM_THREADS"])
    encoder = OnnxEncoder(ENCODER, ENCODER.with_name("tokenizer.json"), threads) if features == "encoder" else None  # fmt: skip
    runs: list[dict[str, float]] = []
    for _ in range(REPEATS if features == "words" else 1):
        run = Experiment(dataset, Settings(features), encoder)  # type: ignore[arg-type]
        overview = run.fit()
        target = targets_from(overview["failures"][:1])
        found = run.investigate(target, verify=VERIFIED)
        run.doubtful()
        began = time.perf_counter()
        suspect = found["suspects"][0]
        run.judge(run.repair("x", Edits(relabel={suspect["id"]: suspect["best_label"]})), target)
        runs.append({**run.seconds, "repair and judge": time.perf_counter() - began})
    texts = ["My top up is gone, where is my money?"]
    single = []
    for _ in range(200):
        began = time.perf_counter()
        run.predict(texts)
        single.append((time.perf_counter() - began) * 1000)
    single.sort()
    return {
        "seconds": {k: round(median(r[k] for r in runs), 3) for k in runs[0]}, "runs": len(runs),
        "one_answer_ms": {"p50": round(single[99], 3), "p95": round(single[189], 3), "p99": round(single[197], 3)},
        "peak_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024),
    }  # fmt: skip


def main() -> None:
    load = os.getloadavg()[0]
    results = {}
    for features in ("words", "encoder"):
        for threads in ("1", "4"):
            done = subprocess.run(  # noqa: S603
                [sys.executable, "-m", "bench.engine_speed", features], check=True,
                capture_output=True, text=True, env=os.environ | {"OMP_NUM_THREADS": threads, "OPENBLAS_NUM_THREADS": threads},
            )  # fmt: skip
            results[f"{features}, {threads} threads"] = json.loads(done.stdout)
    report = {"host": f"{platform.machine()}, {os.cpu_count()} logical CPUs, Python {platform.python_version()}",
              "load_average_before": load, "records": 4636, "labels": 25, "verified": VERIFIED, "results": results}  # fmt: skip
    OUT.write_text(json.dumps(report, indent=1) + "\n")
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        print(json.dumps(measure(sys.argv[1])))
    else:
        main()
