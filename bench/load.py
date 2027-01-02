"""Open-loop load against a running, seeded service.

Requests start on a fixed schedule whether or not earlier ones have finished, and latency counts
from the scheduled start, so a stalled server cannot hide its queue. The client shares the machine
with the service, which lowers the measured capacity.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import resource
import secrets
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import numpy as np

HOME = Path(os.environ.get("ANTIBODY_HOME", ".antibody"))
OUT = Path(__file__).parents[1] / "evidence/load.json"
RUN = {
    "input": {"task": "extract", "text": "Please order 2 mugs."},
    "task_time": "2026-10-05",
}
Send = Callable[[], Awaitable[httpx.Response]]


def percentiles(values: list[float]) -> dict[str, float]:
    """A percentile is reported only when enough samples lie beyond it: 100 above p99, else ten."""
    return {
        f"p{q:g}_ms": round(float(np.percentile(values, q)), 1)
        for q in (50, 95, 99, 99.9, 99.99)
        if len(values) * (100 - q) / 100 >= (100 if q > 99 else 10) - 1e-6
    }


async def window(
    send: Send, rate: float, seconds: float, kept: list[tuple[float, float]] | None = None
) -> dict[str, Any]:
    """``kept`` receives planned start and latency of each answer, for percentiles over several windows."""
    statuses: Counter[str] = Counter()
    accepted: list[float] = []
    starts: list[float] = []
    lateness: list[float] = []
    begin = time.perf_counter() + 0.1

    async def one(due: float) -> None:
        await asyncio.sleep(max(0.0, due - time.perf_counter()))
        lateness.append(time.perf_counter() - due)
        try:
            response = await send()
        except httpx.HTTPError as error:
            statuses[type(error).__name__] += 1
            return
        statuses[str(response.status_code)] += 1
        if response.is_success:
            accepted.append((time.perf_counter() - due) * 1000)
            starts.append(due - begin)

    count = int(rate * seconds)
    await asyncio.gather(*(one(begin + i / rate) for i in range(count)))
    elapsed = time.perf_counter() - begin
    if kept is not None:
        kept += zip(starts, accepted, strict=True)
    return {
        "offered_per_second": rate, "requests": count, "statuses": dict(statuses),
        "goodput_per_second": round(len(accepted) / elapsed, 2), **percentiles(accepted),
        "max_ms": round(max(accepted), 1) if accepted else None,
        "client_lateness_max_ms": round(max(lateness) * 1000, 1),
    }  # fmt: skip


async def login(client: httpx.AsyncClient, accounts: dict[str, Any], role: str) -> None:
    body = {"tenant": accounts["tenant"], "login": role, "password": accounts["passwords"][role]}
    response = await client.post("/v1/session", json=body)
    response.raise_for_status()
    client.headers["X-CSRF-Token"] = response.json()["csrf_token"]


async def measure(base: str) -> dict[str, Any]:
    accounts = json.loads((HOME / "private/demo-accounts.json").read_text())
    limits = httpx.Limits(max_connections=256, max_keepalive_connections=256)
    async with (
        httpx.AsyncClient(base_url=base, timeout=120, limits=limits) as reader,
        httpx.AsyncClient(base_url=base, timeout=120, limits=limits) as writer,
    ):
        await login(reader, accounts, "auditor")
        await login(writer, accounts, "reporter")

        def list_incidents() -> Awaitable[httpx.Response]:
            return reader.get("/v1/incidents")

        def generate() -> Awaitable[httpx.Response]:
            key = {"Idempotency-Key": secrets.token_hex(12)}
            return writer.post("/v1/runs", json=RUN, headers=key)

        for _ in range(20):
            await list_incidents()
        for _ in range(3):
            (await generate()).raise_for_status()
        reads = [await window(list_incidents, r, 6) for r in (25, 50, 100, 200, 400)]
        alone = [(await window(generate, 0.5, 6))]
        runs = alone + [await window(generate, r, 12) for r in (1, 2, 4, 8)]
        overload, health = await asyncio.gather(
            window(generate, 20, 8), window(lambda: reader.get("/livez"), 20, 8)
        )
        await asyncio.sleep(2)
        after = await window(generate, 0.5, 8)
    return {
        "metadata_read": reads, "generation": runs,
        "overload": {"generation": overload, "health_during": health, "generation_after": after},
    }  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8300")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    before = os.getloadavg()[0]
    result = asyncio.run(measure(args.base))
    host = {"machine": platform.machine(), "logical_cpus": os.cpu_count(),
            "load_average_before": round(before, 2),
            "client_peak_rss_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024}  # fmt: skip
    args.out.write_text(json.dumps({"host": host, **result}, indent=1) + "\n")
    for name in ("metadata_read", "generation"):
        for row in result[name]:
            print(name, json.dumps(row))
    print("overload", json.dumps(result["overload"]))


if __name__ == "__main__":
    main()
