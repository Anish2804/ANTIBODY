"""Does an open operator console slow the service down?

Three states take turns at the same load: no browser, the console with its event stream refused, and the console
redrawing on every event. The browser runs on the same machine on purpose, as it does for an operator with a laptop, so its
processor time is part of the cost. Needs `make up`, the recorded experiment, a built site and port 8300 free.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import psycopg
from load import HOME, RUN, percentiles, window
from psycopg.rows import dict_row
from steady import BASE, start, stop

from antibody.seed import seed
from antibody.services.ledger import emit

ROOT = Path(__file__).parents[1]
OUT = ROOT / "evidence/console-cost.json"
STATES = ("no browser", "console without events", "console with events")
ROUNDS, SECONDS, READS, EVENTS = 4, 15, 100, 2  # reads and events for each second


def console(state: str, tenant: str, password: str) -> subprocess.Popen[str] | None:
    if state == STATES[0]:
        return None
    mode = "silent" if state == STATES[1] else "shown"
    process = subprocess.Popen(  # noqa: S603
        ["node", "tests/console.open.ts", BASE, tenant, mode],  # noqa: S607
        cwd=ROOT / "web", stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    assert process.stdin is not None
    assert process.stdout is not None
    process.stdin.write(password + "\n")
    process.stdin.flush()
    if process.stdout.readline().strip() != "ready":
        raise SystemExit("the console did not open")
    return process


def close(process: subprocess.Popen[str] | None) -> int:
    if process is None:
        return 0
    out, _ = process.communicate("done\n", timeout=30)
    return int(json.loads(out)["reloads"])


def make_events(url: str, tenant: str, until: threading.Event) -> None:
    with psycopg.connect(url, row_factory=dict_row, autocommit=True) as owner:
        while not until.wait(1 / EVENTS):
            emit(owner, tenant, "job", f"job_{secrets.token_hex(8)}", "job.progress")


async def measure(
    passwords: dict[str, str], tenant: str
) -> tuple[list[float], list[float], dict[str, int]]:
    async with (
        httpx.AsyncClient(base_url=BASE, timeout=60) as reader,
        httpx.AsyncClient(base_url=BASE, timeout=60) as writer,
    ):
        for client, role in ((reader, "auditor"), (writer, "reporter")):
            body = {"tenant": tenant, "login": f"{role}@{tenant}", "password": passwords[role]}
            response = await client.post("/v1/session", json=body)
            client.headers["X-CSRF-Token"] = response.raise_for_status().json()["csrf_token"]
        for _ in range(20):
            await reader.get("/v1/incidents")
        answers: list[float] = []
        end = time.perf_counter() + SECONDS

        async def ask() -> None:
            while time.perf_counter() < end:
                began = time.perf_counter()
                sent = await writer.post(
                    "/v1/runs", json=RUN, headers={"Idempotency-Key": secrets.token_hex(12)}
                )
                sent.raise_for_status()
                answers.append(time.perf_counter() - began)

        waits: list[tuple[float, float]] = []
        part, _ = await asyncio.gather(
            window(lambda: reader.get("/v1/incidents"), READS, SECONDS, waits), ask()
        )
        return [w for _, w in waits], answers, part["statuses"]


def main() -> None:
    url, tenant = os.environ["ANTIBODY_DATABASE_URL"], f"console-{secrets.token_hex(4)}"
    with psycopg.connect(url, row_factory=dict_row) as owner:
        passwords = seed(owner, HOME, 0, tenant)
    before = os.getloadavg()[0]
    process, _ = start(cold=False)
    found: dict[str, list[dict[str, Any]]] = {s: [] for s in STATES}
    waits: dict[str, list[float]] = {s: [] for s in STATES}
    try:
        asyncio.run(measure(passwords, tenant))  # warm-up, not counted
        for turn in range(ROUNDS):
            # Every state takes every place in the order, so a machine that warms up favours none.
            for state in (*STATES[turn % 3 :], *STATES[: turn % 3]):
                done = threading.Event()
                events = threading.Thread(target=make_events, args=(url, tenant, done))
                browser = console(state, tenant, passwords["auditor"])
                events.start()
                reads, answers, statuses = asyncio.run(measure(passwords, tenant))
                done.set()
                events.join()
                waits[state] += reads
                found[state].append({
                    "round": turn, "read_p50_ms": round(float(np.median(reads)), 2), "read_p99_ms": percentiles(reads)["p99_ms"],
                    "answer_median_seconds": round(statistics.median(answers), 3), "answers": len(answers),
                    "statuses": statuses, "console_reloads": close(browser),
                })  # fmt: skip
                print(state, json.dumps(found[state][-1]), flush=True)
    finally:
        stop(process)
    first = found[STATES[0]]
    result = {
        "rounds": ROUNDS, "seconds_each": SECONDS, "reads_per_second": READS, "events_per_second": EVENTS,
        "load_average_before": round(before, 2), "python": sys.version.split()[0],
        "all_reads": {s: {"requests": len(w), **percentiles(w)} for s, w in waits.items()},
        "slower_than_without_browser": {
            s: {m: [round(r[m] - f[m], 3) for r, f in zip(rows, first, strict=True)]
                for m in ("read_p50_ms", "read_p99_ms", "answer_median_seconds")}
            for s, rows in found.items() if s != STATES[0]
        },
        "runs": found,
    }  # fmt: skip
    if OUT.exists():
        result |= {k: v for k, v in json.loads(OUT.read_text()).items() if k not in result}
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(
        json.dumps(
            {k: v for k, v in result.items() if k not in ("runs", "before_reloads_were_paced")},
            indent=1,
        )
    )


if __name__ == "__main__":
    main()
