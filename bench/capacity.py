"""Closed-loop capacity of the API, admission of jobs, lag of events, and what a request costs.

Every client waits for its answer before it asks again, so the load follows the service; `bench/load.py` is the open-loop
counterpart. The script starts its own API on a disposable database. No question is asked, so no model is loaded.
The clients share the machine with the service, which lowers the figures.

    uv run python -m bench.capacity
"""

from __future__ import annotations

import asyncio
import json
import os
import platform
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

import httpx
import psycopg
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg.types.json import Json

from antibody.domain.access import Principal
from antibody.domain.manifest import Bundle
from antibody.services import auth, intake, ledger, workspace
from antibody.store.db import Database, database_url, migrate
from antibody.workbench import datasets
from bench.load import percentiles

OUT = Path(__file__).parents[1] / "evidence/capacity.json"
NAME = "antibody_bench_capacity"
PORT, METRICS = 8450, 9450
PASSWORD = secrets.token_urlsafe(16)
CLIENTS = (1, 2, 4, 8, 16, 32)
SECONDS = 4.0
TENANTS = 80
CASES = 50


class Server:
    def __init__(self, url: str, home: str) -> None:
        env = {
            **os.environ, "ANTIBODY_DATABASE_URL": url, "ANTIBODY_HOME": home,
            "ANTIBODY_METRICS_PORT": str(METRICS), "ANTIBODY_INSECURE_COOKIES": "1",
        }  # fmt: skip
        self.process = subprocess.Popen(  # noqa: S603
            [str(Path(sys.executable).with_name("antibody")), "serve", "--port", str(PORT)], env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )  # fmt: skip

    def cpu_seconds(self) -> float:
        fields = Path(f"/proc/{self.process.pid}/stat").read_text().rsplit(")", 1)[1].split()
        return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")

    def memory_mib(self) -> dict[str, float]:
        """PSS counts a page shared with other processes only in part."""
        found = dict(
            line.split(":", 1)
            for line in Path(f"/proc/{self.process.pid}/smaps_rollup").read_text().splitlines()[1:]
        )
        return {k: round(int(found[k].split()[0]) / 1024, 1) for k in ("Rss", "Pss")}

    def metric(self, name: str) -> float:
        with urllib.request.urlopen(f"http://127.0.0.1:{METRICS}/metrics") as page:
            for line in page.read().decode().splitlines():
                if line.startswith(name + " "):
                    return float(line.split()[1])
        raise KeyError(name)


async def sign_in(base: str, tenant: str) -> httpx.AsyncClient:
    client = httpx.AsyncClient(
        base_url=base,
        timeout=30,
        limits=httpx.Limits(max_connections=64, max_keepalive_connections=64),
    )
    body = {"tenant": tenant, "login": tenant, "password": PASSWORD}
    response = await client.post("/v1/session", json=body)
    response.raise_for_status()
    client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    return client


async def closed_loop(client: httpx.AsyncClient, clients: int) -> dict[str, Any]:
    taken: list[float] = []
    alive: list[float] = []
    failed = 0
    end = time.perf_counter() + SECONDS

    async def one() -> None:
        nonlocal failed
        while (begin := time.perf_counter()) < end:
            response = await client.get("/v1/incidents")
            failed += not response.is_success
            taken.append((time.perf_counter() - begin) * 1000)

    async def watch() -> None:
        # Answered by the event loop itself, so its time shows how long the loop keeps others waiting.
        while (begin := time.perf_counter()) < end:
            await client.get("/livez")
            alive.append((time.perf_counter() - begin) * 1000)
            await asyncio.sleep(0.005)

    begin = time.perf_counter()
    await asyncio.gather(watch(), *(one() for _ in range(clients)))
    return {
        "clients": clients, "requests": len(taken), "failed": failed,
        "per_second": round(len(taken) / (time.perf_counter() - begin), 1), **percentiles(taken),
        "event_loop": percentiles(alive),
    }  # fmt: skip


async def admit(
    sessions: dict[str, httpx.AsyncClient], dataset: dict[str, str], together: int
) -> dict[str, Any]:
    """Queue real experiments, five per tenant, which is the limit of waiting jobs."""
    taken: list[float] = []
    statuses: dict[int, int] = {}
    gate = asyncio.Semaphore(together)

    async def one(tenant: str) -> None:
        async with gate:
            begin = time.perf_counter()
            response = await sessions[tenant].post(
                "/v1/lab/experiments", json={"dataset_id": dataset[tenant]},
                headers={"Idempotency-Key": secrets.token_hex(12)},
            )  # fmt: skip
            taken.append((time.perf_counter() - begin) * 1000)
            statuses[response.status_code] = statuses.get(response.status_code, 0) + 1

    await asyncio.gather(*(one(t) for _ in range(5) for t in sessions))
    return {"at_once": together, "jobs": len(taken), "statuses": statuses, **percentiles(taken)}


async def event_lag(client: httpx.AsyncClient, db: Database, tenant: str) -> dict[str, Any]:
    """From the commit of a change to its arrival at a connected console."""
    sent: dict[str, float] = {}
    lags: list[float] = []
    count = 210

    async def read() -> None:
        async with client.stream("GET", "/v1/events") as stream:
            async for line in stream.aiter_lines():
                if line.startswith("data:") and (name := line.partition('"lag-')[2][:16]) in sent:
                    lags.append((time.perf_counter() - sent[name]) * 1000)
                    if len(lags) == count:
                        return

    def change(name: str) -> None:
        with db.tx() as tx:
            ledger.emit(tx, tenant, "bench", f"lag-{name}", "bench.event")
        sent[name] = time.perf_counter()

    reader = asyncio.create_task(read())
    await asyncio.sleep(1)
    for _ in range(count):
        await asyncio.to_thread(change, secrets.token_hex(8))
        await asyncio.sleep(0.05 + secrets.randbelow(50) / 1000)
    await asyncio.wait_for(reader, 30)
    return {"events": len(lags), **percentiles(lags), "max_ms": round(max(lags), 1)}


def fill(owner: psycopg.Connection[dict[str, Any]], tenant: str) -> None:
    """Enough reported answers for a full first page."""
    digest = intake.save_bundle(owner, tenant, Bundle(
        base_sha256="b", adapter_path=None, adapter_sha256=None, prompt="json_v1",
        corpus_revision="c", retriever="effective", parser="strict", tool="deadline_v2",
    ))  # fmt: skip
    trace = Json({"error": None, "parsed": {"item": "mug"}, "retrieved": [], "raw": "{}"})
    for i in range(CASES):
        owner.execute(
            "INSERT INTO runs (tenant_id, run_id, bundle_digest, principal_id, task, input, "
            "task_time, cohort, state, trace, final_answer) VALUES (%s, %s, %s, 'p', 'extract', %s, "
            "'2026-10-05', 'stable', 'COMPLETED', %s, 'Order 2 mugs')",
            (tenant, f"run_{i}", digest, Json({"text": f"Please order {i} mugs"}), trace),
        )  # fmt: skip
        owner.execute(
            "INSERT INTO incidents (tenant_id, incident_id, run_id, status, severity) "
            "VALUES (%s, %s, %s, 'RECEIVED', 'low')", (tenant, f"inc_{i}", f"run_{i}"),
        )  # fmt: skip


def prepare(url: str) -> dict[str, str]:
    questions = datasets.load_file("examples/questions.csv")
    stored = {}
    with psycopg.connect(url, row_factory=dict_row) as owner:
        for i in range(TENANTS):
            tenant = f"capacity{i}"
            person = auth.provision(owner, tenant, tenant, PASSWORD, ["ml_operator"])
            who = Principal(person, tenant, frozenset({"ml_operator"}))
            if not i:
                fill(owner, tenant)
            stored[tenant] = workspace.add_dataset(owner, who, questions)["dataset_id"]
    return stored


def transactions(url: str) -> int:
    with psycopg.connect(url) as connection:
        row = connection.execute(
            "SELECT xact_commit FROM pg_stat_database WHERE datname = current_database()"
        ).fetchone()
    return int(row[0]) if row else 0


async def measure(server: Server, url: str, stored: dict[str, str]) -> dict[str, Any]:
    base = f"http://127.0.0.1:{PORT}"
    started = time.perf_counter()
    async with httpx.AsyncClient(base_url=base) as probe:
        while True:
            try:
                if (await probe.get("/readyz")).is_success:
                    break
            except httpx.TransportError:
                pass
            if time.perf_counter() - started > 60:
                raise TimeoutError("the API did not start")
            await asyncio.sleep(0.1)
    ready = time.perf_counter() - started
    idle = server.memory_mib()
    sessions = {tenant: await sign_in(base, tenant) for tenant in stored}
    first = next(iter(sessions.values()))
    for _ in range(50):
        await first.get("/v1/incidents")
    size = len((await first.get("/v1/incidents")).content)
    steps = [await closed_loop(first, n) for n in CLIENTS]
    knee = max(steps, key=lambda s: s["per_second"])
    cpu, waited, commits = server.cpu_seconds(), server.metric("antibody_database_wait_seconds_sum"), transactions(url)  # fmt: skip
    sample = await closed_loop(first, 8)
    await asyncio.sleep(1.5)  # the database publishes its counters once a second
    cost = {
        "clients": 8, "requests": sample["requests"],
        "cpu_ms_per_request": round(1000 * (server.cpu_seconds() - cpu) / sample["requests"], 3),
        "transactions_per_request": round((transactions(url) - commits) / sample["requests"], 2),
        "pool_wait_ms_per_request": round(
            1000 * (server.metric("antibody_database_wait_seconds_sum") - waited)
            / sample["requests"], 3),
        "response_bytes": size,
    }  # fmt: skip
    half = dict(list(sessions.items())[: TENANTS // 2])
    rest = {k: v for k, v in sessions.items() if k not in half}
    admission = [await admit(half, stored, 1), await admit(rest, stored, 8)]
    db = Database(url, size=2)
    lag = await event_lag(first, db, next(iter(stored)))
    db.close()
    for client in sessions.values():
        await client.aclose()
    return {
        "ready_seconds": round(ready, 2), "metadata_read": steps,
        "most_per_second": knee["per_second"], "most_at_clients": knee["clients"],
        "normal_load_at_most_per_second": round(0.7 * knee["per_second"], 1),
        "cost": cost, "job_admission": admission, "event_lag": lag,
        "memory_mib": {"idle": idle, "after": server.memory_mib()},
        "requests_per_second_per_gib": round(
            knee["per_second"] / (server.memory_mib()["Pss"] / 1024), 1),
    }  # fmt: skip


def main() -> None:
    owner_url = database_url()
    url = make_conninfo(owner_url, dbname=NAME)
    with psycopg.connect(owner_url, autocommit=True) as owner:
        owner.execute(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)")
        owner.execute(f"CREATE DATABASE {NAME}")
        try:
            with psycopg.connect(url, row_factory=dict_row) as connection:
                migrate(connection)
            stored = prepare(url)
            before = os.getloadavg()[0]
            with tempfile.TemporaryDirectory() as home:
                server = Server(url, home)
                try:
                    result = asyncio.run(measure(server, url, stored))
                finally:
                    server.process.terminate()
                    server.process.wait(20)
        finally:
            owner.execute(f"DROP DATABASE {NAME} WITH (FORCE)")
    host = {"machine": platform.machine(), "logical_cpus": os.cpu_count(),
            "load_average_before": round(before, 2), "seconds_per_step": SECONDS}  # fmt: skip
    OUT.write_text(json.dumps({"host": host, **result}, indent=1) + "\n")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
