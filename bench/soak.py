"""Steady mixed load for several minutes: errors, latency drift and memory growth.

Needs a running seeded service that lets one account ask as often as the load does
(`ANTIBODY_RUNS_PER_MINUTE=1000`). The offered generation rate is about 70% of the measured capacity
in evidence/load.json, so a refusal or an error makes this fail.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import time
import urllib.request
from pathlib import Path
from typing import Any

import httpx
from load import HOME, RUN, login, window

OUT = Path(__file__).parents[1] / "evidence/soak.json"
METRICS = "http://127.0.0.1:9300/metrics"


def gauges() -> dict[str, float]:
    text = urllib.request.urlopen(METRICS, timeout=5).read().decode()
    wanted = {"process_resident_memory_bytes": "rss_mib", "process_open_fds": "open_files"}
    found = {}
    for name, label in wanted.items():
        value = float(re.search(rf"^{name} (\S+)", text, re.M)[1])  # type: ignore[index]
        found[label] = round(value / 2**20, 1) if name.endswith("bytes") else value
    return found


async def drive(base: str, minutes: int, generate: float, read: float) -> dict[str, Any]:
    accounts = json.loads((HOME / "private/demo-accounts.json").read_text())
    slices = []
    async with (
        httpx.AsyncClient(base_url=base, timeout=60) as reporter,
        httpx.AsyncClient(base_url=base, timeout=60) as auditor,
    ):
        await login(reporter, accounts, "reporter")
        await login(auditor, accounts, "auditor")
        for minute in range(minutes):
            generation, reads = await asyncio.gather(
                window(lambda: reporter.post("/v1/runs", json=RUN, headers=key()), generate, 60),
                window(lambda: auditor.get("/v1/incidents"), read, 60),
            )
            slices.append({"minute": minute + 1, "generation": generation, "reads": reads,
                           **gauges()})  # fmt: skip
            print(json.dumps(slices[-1]), flush=True)
    return {
        "generation_per_second": generate, "reads_per_second": read,
        "load_average": os.getloadavg(), "started": time.strftime("%Y-%m-%d"), "slices": slices,
    }  # fmt: skip


def key() -> dict[str, str]:
    return {"Idempotency-Key": os.urandom(12).hex()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8300")
    parser.add_argument("--minutes", type=int, default=5)
    parser.add_argument("--generate", type=float, default=0.9)
    parser.add_argument("--read", type=float, default=20)
    args = parser.parse_args()
    report = asyncio.run(drive(args.base, args.minutes, args.generate, args.read))
    refused = sum(
        n for s in report["slices"] for part in ("generation", "reads")
        for status, n in s[part]["statuses"].items() if not status.startswith("2")
    )  # fmt: skip
    if refused:
        raise SystemExit(f"{refused} requests failed; {OUT.name} is unchanged")
    OUT.write_text(json.dumps(report, indent=1) + "\n")


if __name__ == "__main__":
    main()
