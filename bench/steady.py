"""Five independent runs of the service at a fixed load, judged by configs/benchmarks.yaml.

Every run starts a new API process after the model file was dropped from memory, so the time to the
first answer is a cold recovery. Results are kept per day; run it again on another day to see how far
days differ. Port 8300 must be free and the demonstration tenant seeded.
"""

from __future__ import annotations

import asyncio
import json
import multiprocessing
import os
import re
import secrets
import statistics
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Awaitable
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import yaml
from load import HOME, RUN, login, percentiles, window

ROOT = Path(__file__).parents[1]
OUT = ROOT / "evidence/steady.json"
BASE, METRICS = "http://127.0.0.1:8300", ("read_p99_ms", "answer_median_seconds", "failed_requests",
                                         "api_peak_mib", "ready_seconds", "cold_recovery_seconds")  # fmt: skip
RUNS, READS_PER_SECOND, QUESTIONS = 5, 400, 15
CLIENTS, WINDOWS, WINDOW_SECONDS = 2, 5, 11
WARM_UP = (
    1  # seconds at the start of a window, reported apart: the client opens its connections then
)
Waits = list[tuple[float, float]]


async def read_windows(cookies: dict[str, str]) -> tuple[Waits, Counter[str], float]:
    """A request only starts a new window after the last one was answered, which bounds the client's own queue."""
    waits: Waits = []
    statuses: Counter[str] = Counter()
    late = 0.0
    limits = httpx.Limits(max_connections=128, max_keepalive_connections=128)
    async with httpx.AsyncClient(
        base_url=BASE, timeout=30, limits=limits, cookies=cookies
    ) as client:

        def read() -> Awaitable[httpx.Response]:
            return client.get("/v1/incidents")

        for _ in range(50):
            await read()
        for _ in range(WINDOWS):
            part = await window(read, READS_PER_SECOND / CLIENTS, WINDOW_SECONDS, waits)
            statuses.update(part["statuses"])
            late = max(late, part["client_lateness_max_ms"])
    return waits, statuses, late


def reader(cookies: dict[str, str]) -> tuple[Waits, Counter[str], float]:
    return asyncio.run(read_windows(cookies))


def forget(path: Path) -> None:
    """Drop a file from the page cache. Needs no rights beyond reading it."""
    with path.open("rb") as handle:
        os.posix_fadvise(handle.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)


def start(cold: bool) -> tuple[subprocess.Popen[bytes], float]:
    if cold:
        forget(Path(os.environ["ANTIBODY_BASE_MODEL"], "model.safetensors"))
        for adapter in (HOME / "artifacts").rglob("adapter.safetensors"):
            forget(adapter)
    begin = time.perf_counter()
    process = subprocess.Popen(  # noqa: S603
        [str(Path(sys.executable).with_name("antibody")), "serve"],
        env={**os.environ, "ANTIBODY_INSECURE_COOKIES": "1", "ANTIBODY_RUNS_PER_MINUTE": "1000"},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    with httpx.Client(base_url=BASE, timeout=5) as client:
        while True:
            if process.poll() is not None:
                raise SystemExit("the service exited; is port 8300 in use?")
            try:
                if client.get("/readyz").is_success:
                    return process, time.perf_counter() - begin
            except httpx.TransportError:
                pass
            time.sleep(0.02)


def stop(process: subprocess.Popen[bytes]) -> None:
    process.terminate()
    process.wait(20)


def peak_mib(process: subprocess.Popen[bytes]) -> int:
    found = re.search(r"VmHWM:\s+(\d+)", Path(f"/proc/{process.pid}/status").read_text())
    assert found is not None
    return round(int(found[1]) / 1024)


async def load(
    accounts: dict[str, Any], process: subprocess.Popen[bytes], began: float
) -> tuple[dict[str, Any], list[float]]:
    async with (
        httpx.AsyncClient(base_url=BASE, timeout=60) as auditor,
        httpx.AsyncClient(base_url=BASE, timeout=60) as writer,
    ):
        await login(writer, accounts, "reporter")

        async def ask() -> float:
            started = time.perf_counter()
            response = await writer.post(
                "/v1/runs", json=RUN, headers={"Idempotency-Key": secrets.token_hex(12)}
            )
            response.raise_for_status()
            if response.json()["answer"] is None:
                raise SystemExit("the first answer after a start is not usable")
            return time.perf_counter() - started

        await ask()
        recovered = time.perf_counter() - began
        answers = [await ask() for _ in range(QUESTIONS)]
        after_answers = peak_mib(process)
        await login(auditor, accounts, "auditor")
        cookies = dict(auditor.cookies)
    # One Python client cannot start 400 requests a second for long without falling behind itself.
    with multiprocessing.get_context("spawn").Pool(CLIENTS) as pool:
        parts = pool.map(reader, [cookies] * CLIENTS)
    waits = [w for part, _, _ in parts for at, w in part if at >= WARM_UP]
    opening = [w for part, _, _ in parts for at, w in part if at < WARM_UP]
    statuses = sum((found for _, found, _ in parts), Counter[str]())
    failed = sum(n for status, n in statuses.items() if status not in ("200", "429"))
    shown = percentiles(waits)
    return {
        "cold_recovery_seconds": round(recovered, 2),
        "answer_median_seconds": round(statistics.median(answers), 3),
        "answer_range_seconds": [round(min(answers), 3), round(max(answers), 3)],
        "read_p50_ms": shown["p50_ms"], "read_p99_ms": shown["p99_ms"], "reads": statuses.total(),
        "read_max_ms": round(max(waits), 1), "failed_requests": failed, "statuses": dict(statuses),
        "warm_up_p99_ms": percentiles(opening)["p99_ms"], "client_lateness_max_ms": max(late for _, _, late in parts),
        "peak_mib_after_answers": after_answers, "api_peak_mib": peak_mib(process),
    }, waits  # fmt: skip


def one_run(accounts: dict[str, Any]) -> tuple[dict[str, Any], list[float]]:
    process, warm = start(cold=False)
    stop(process)
    began = time.perf_counter()
    process, cold = start(cold=True)
    try:
        measured, waits = asyncio.run(load(accounts, process, began))
    finally:
        stop(process)
    return {
        "ready_seconds": round(warm, 2),
        "ready_cold_seconds": round(cold, 2),
        **measured,
    }, waits


def main() -> None:
    targets = yaml.safe_load((ROOT / "configs/benchmarks.yaml").read_text())
    accounts = json.loads((HOME / "private/demo-accounts.json").read_text())
    before = os.getloadavg()[0]
    runs, waits = [], []
    for _ in range(RUNS):
        run, seen = one_run(accounts)
        runs.append(run)
        waits += seen
        print(json.dumps(run), flush=True)
    summary = {
        name: {
            "median": statistics.median(r[name] for r in runs),
            "range": [min(r[name] for r in runs), max(r[name] for r in runs)],
            "reaches_target": max(r[name] for r in runs) <= targets["metrics"][name]["target"],
        }
        for name in METRICS
    }
    commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True,  # noqa: S607
                            check=True, cwd=ROOT).stdout.strip()  # fmt: skip
    kept = json.loads(OUT.read_text()) if OUT.exists() else {}
    kept[str(date.today())] = {
        "commit": commit, "targets": targets["version"], "load_average_before": round(before, 2),
        "reads_of_all_runs": {"requests": len(waits), **percentiles(waits),
                              "slowest_ms": [round(float(v), 1) for v in np.sort(waits)[-5:]]},
        "summary": summary, "runs": runs,
    }  # fmt: skip
    OUT.write_text(json.dumps(kept, indent=1) + "\n")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
