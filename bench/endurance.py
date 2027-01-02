"""Hours of normal load on a separate installation: errors, latency drift, memory, files and heat.

Builds the committed version as `make staging` does, with its own database, home and ports. Every minute is written at
once, so a run that is cut short keeps what it measured. It waits for mains power, and stops early on low battery or a
full disk. Every ten minutes the worker also trains a classifier.

    uv run python bench/endurance.py --hours 8 --not-before 22:30
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import sys
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any

import httpx
import psycopg
from load import RUN, login, window
from psycopg import sql

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import staging  # noqa: E402

OUT = ROOT / "evidence/endurance.json"
FREE_GIB, BATTERY = 1.5, 40
GENERATE, READ = 0.9, 20
SIGN_IN_MINUTES, TRAIN_MINUTES = 60, 10


def mains() -> bool:
    return any(
        p.read_text().strip() == "1" for p in Path("/sys/class/power_supply").glob("*/online")
    )


def battery() -> int:
    found = [int(p.read_text()) for p in Path("/sys/class/power_supply").glob("BAT*/capacity")]
    return min(found, default=100)


def hottest() -> float:
    values = [int(p.read_text()) for p in Path("/sys/class/thermal").glob("thermal_zone*/temp")]
    return max(values, default=0) / 1000


def processes() -> dict[str, float]:
    found = {}
    for name, port in (("api", staging.METRICS), ("worker", staging.METRICS + 1)):
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=10) as page:
            text = page.read().decode()
        for metric, label, scale in (("process_resident_memory_bytes", "rss_mib", 2**20),
                                     ("process_open_fds", "open_files", 1)):  # fmt: skip
            value = re.search(rf"^{metric} (\S+)", text, re.M)
            assert value
            found[f"{name}_{label}"] = round(float(value[1]) / scale, 1)
    return found


def key() -> dict[str, str]:
    return {"Idempotency-Key": os.urandom(12).hex()}


async def train(client: httpx.AsyncClient, dataset: str) -> str:
    made = await client.post("/v1/lab/experiments", json={"dataset_id": dataset}, headers=key())
    made.raise_for_status()
    for _ in range(100):
        await asyncio.sleep(0.5)
        status = (await client.get(f"/v1/jobs/{made.json()['job_id']}")).json()["status"]
        if status in ("SUCCEEDED", "FAILED_FINAL", "QUARANTINED", "CANCELLED"):
            return str(status)
    return "NOT_FINISHED"


async def drive(minutes: int, log: Path) -> tuple[list[dict[str, Any]], str]:
    accounts = json.loads((staging.STAGING / "private/demo-accounts.json").read_text())
    rows: list[dict[str, Any]] = []
    async with (
        httpx.AsyncClient(base_url=staging.BASE, timeout=60) as reporter,
        httpx.AsyncClient(base_url=staging.BASE, timeout=60) as auditor,
        httpx.AsyncClient(base_url=staging.BASE, timeout=60) as operator,
    ):
        dataset = ""
        for minute in range(minutes):
            # Sessions end after eight hours, so people sign in again during the run.
            if minute % SIGN_IN_MINUTES == 0:
                for client, role in (
                    (reporter, "reporter"),
                    (auditor, "auditor"),
                    (operator, "ml_operator"),
                ):
                    await login(client, accounts, role)
            if not dataset:
                stored = await operator.post(
                    "/v1/lab/datasets", params={"name": "endurance", "format": "csv"},
                    content=(ROOT / "examples/questions.csv").read_bytes(),
                    headers=key() | {"Content-Type": "application/octet-stream"},
                )  # fmt: skip
                stored.raise_for_status()
                dataset = stored.json()["dataset_id"]
            work = [
                window(lambda: reporter.post("/v1/runs", json=RUN, headers=key()), GENERATE, 60),
                window(lambda: auditor.get("/v1/incidents"), READ, 60),
            ]
            job = (
                asyncio.create_task(train(operator, dataset))
                if minute % TRAIN_MINUTES == 0
                else None
            )
            generation, reads = await asyncio.gather(*work)
            rows.append({
                "minute": minute + 1, "generation": generation, "reads": reads,
                "training": await job if job else None, **processes(), "celsius": hottest(),
                "load_average": round(os.getloadavg()[0], 2), "mains": mains(),
            })  # fmt: skip
            with log.open("a") as handle:
                handle.write(json.dumps(rows[-1]) + "\n")
            if not mains() and battery() < BATTERY:
                return rows, "battery low"
            if shutil.disk_usage("/").free < FREE_GIB * 2**30:
                return rows, "disk nearly full"
    return rows, "completed"


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Hours are compared, because a slow leak or slowdown does not show within minutes."""

    def totals(kind: str) -> dict[str, int]:
        counts: dict[str, int] = {}
        for row in rows:
            for status, n in row[kind]["statuses"].items():
                counts[status] = counts.get(status, 0) + n
        return counts

    hours = [rows[i : i + 60] for i in range(0, len(rows), 60)]
    return {
        "minutes": len(rows), "generation": totals("generation"), "reads": totals("reads"),
        "training": [r["training"] for r in rows if r["training"]],
        "hours": [
            {
                "median_answer_ms": median(r["generation"]["p50_ms"] for r in part),
                "slowest_answer_ms": max(r["generation"]["max_ms"] or 0 for r in part),
                "median_read_p95_ms": median(r["reads"]["p95_ms"] for r in part),
                **{name: median(r[name] for r in part) for name in
                   ("api_rss_mib", "worker_rss_mib", "api_open_files", "worker_open_files", "celsius")},
            }
            for part in hours
        ],
        "minutes_on_battery": sum(not r["mains"] for r in rows),
    }  # fmt: skip


def wait(not_before: str) -> None:
    now = datetime.now()
    hour, minute = map(int, not_before.split(":"))
    start = now.replace(hour=hour, minute=minute, second=0)
    # Just after midnight the evening of the day before is meant.
    if now.hour < 6 and hour >= 18:
        start -= timedelta(days=1)
    while datetime.now() < start or not mains():
        time.sleep(20)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hours", type=float, default=8)
    parser.add_argument("--not-before", help="HH:MM; also waits for mains power")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    staging.DATABASE, staging.STAGING = "antibody_endurance", staging.HOME / "endurance"
    staging.PORT, staging.METRICS = 8460, 9460
    staging.BASE = f"http://127.0.0.1:{staging.PORT}"
    commit, folder = staging.build("HEAD")
    print(f"{commit[:7]} is built; waiting for the start", flush=True)
    if args.not_before:
        wait(args.not_before)
    env = staging.environment() | {
        "ANTIBODY_RUNS_PER_MINUTE": "120", "ANTIBODY_INSECURE_COOKIES": "1",
    }  # fmt: skip
    staging.reset()
    command = str(folder / ".venv/bin/antibody")
    for step in ("migrate", "seed"):
        staging.sh(command, step, cwd=folder, env=env)
    started = datetime.now().astimezone().isoformat(timespec="seconds")
    print(f"started {started}", flush=True)
    log = staging.STAGING / "minutes.jsonl"
    try:
        with staging.running(folder, env, "endurance"):
            rows, ending = asyncio.run(drive(int(args.hours * 60), log))
    except BaseException as error:
        rows, ending = [json.loads(x) for x in log.read_text().splitlines()], type(error).__name__
    if rows:
        report = {"commit": commit, "started": started, "ending": ending,
                  "offered": {"questions_per_second": GENERATE, "reads_per_second": READ},
                  **summary(rows)}  # fmt: skip
        args.out.write_text(json.dumps(report, indent=1) + "\n")
    with psycopg.connect(os.environ["ANTIBODY_DATABASE_URL"], autocommit=True) as admin:
        admin.execute(
            sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(staging.DATABASE))
        )
    print(f"ended: {ending}, {len(rows)} minutes", flush=True)


if __name__ == "__main__":
    main()
