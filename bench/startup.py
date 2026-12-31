"""Fresh API processes: time to readiness, first and warm answers, memory. Port 8300 must be free.

"Cold" here means a new process. The operating system's file cache is left alone.
"""

from __future__ import annotations

import json
import os
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
from load import HOME, RUN

BASE = "http://127.0.0.1:8300"
OUT = Path(__file__).parents[1] / "evidence/startup.json"
STARTS = 5
WARM = 12


def one_start(accounts: dict[str, Any]) -> dict[str, float]:
    begin = time.perf_counter()
    process = subprocess.Popen(  # noqa: S603
        [str(Path(sys.executable).with_name("antibody")), "serve"],
        env={**os.environ, "ANTIBODY_INSECURE_COOKIES": "1"},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    try:
        with httpx.Client(base_url=BASE, timeout=60) as client:
            while True:
                if process.poll() is not None:
                    raise SystemExit("the service exited; is port 8300 in use?")
                try:
                    if client.get("/readyz").is_success:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(0.02)
            ready = time.perf_counter() - begin
            login = {"tenant": accounts["tenant"], "login": "reporter",
                     "password": accounts["passwords"]["reporter"]}  # fmt: skip
            token = client.post("/v1/session", json=login).raise_for_status().json()["csrf_token"]
            seconds = []
            for _ in range(1 + WARM):
                started = time.perf_counter()
                client.post("/v1/runs", json=RUN, headers={
                    "X-CSRF-Token": token, "Idempotency-Key": os.urandom(12).hex(),
                }).raise_for_status()  # fmt: skip
                seconds.append(time.perf_counter() - started)
        status = Path(f"/proc/{process.pid}/status").read_text()
        peak = int(re.search(r"VmHWM:\s+(\d+)", status)[1]) / 1024  # type: ignore[index]
    finally:
        process.terminate()
        process.wait(20)
    return {
        "ready_seconds": round(ready, 2), "first_answer_seconds": round(seconds[0], 3),
        "warm_answer_median_seconds": round(statistics.median(seconds[1:]), 3),
        "peak_rss_mib": round(peak),
    }  # fmt: skip


def main() -> None:
    accounts = json.loads((HOME / "private/demo-accounts.json").read_text())
    starts = [one_start(accounts) for _ in range(STARTS)]
    summary = {key: {"median": statistics.median(s[key] for s in starts),
                     "range": [min(s[key] for s in starts), max(s[key] for s in starts)]}
               for key in starts[0]}  # fmt: skip
    OUT.write_text(json.dumps({"starts": starts, "summary": summary}, indent=1) + "\n")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
