"""Workspace jobs on a disposable database: a killed worker, then steady work with memory watched.

Needs ANTIBODY_DATABASE_URL with the right to create a database. Workers are separate processes.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from statistics import quantiles
from typing import Any

import psycopg
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row

from antibody.domain.access import Principal
from antibody.services import workspace
from antibody.store.db import Database, database_url, migrate
from antibody.workbench import datasets

OUT = Path(__file__).parents[1] / "evidence/lab-workspace.json"
NAME = "antibody_bench_workspace"
WHO = Principal("bench", "bench", frozenset({"ml_operator"}))
STEADY_SECONDS = 60
TARGETS = [{"text": "My top-up hasn't gone through, what happened?", "label": "top_up_failed",
            "record_id": None}]  # fmt: skip
INVESTIGATE = {"targets": TARGETS, "methods": ["influence", "random"], "shown": 10, "verify": 10}


def work(url: str) -> None:
    """One worker process. Only workspace jobs exist here, so no language model is loaded."""
    from antibody.services.releases import load_policy
    from antibody.worker import Worker

    class Handlers:
        handlers: dict[str, Any] = {}  # noqa: RUF012

    db = Database(url, size=3)
    handle = workspace.Workspace(db, None, 1).handle
    Handlers.handlers[workspace.JOB] = handle
    worker = Worker(f"bench-{os.getpid()}", db, Handlers(), load_policy(Path("configs/release.yaml")), {})  # type: ignore[arg-type]  # fmt: skip
    worker.run_forever(0.05)


def start(url: str) -> subprocess.Popen[bytes]:
    return subprocess.Popen([sys.executable, "-m", "bench.workspace", "work", url])  # noqa: S603


def resident_mib(pid: int) -> float:
    status = Path(f"/proc/{pid}/status").read_text()
    return int(status.split("VmRSS:")[1].split()[0]) / 1024


def finish(db: Database, stage_id: str, limit: float = 150) -> dict[str, Any]:
    until = time.monotonic() + limit
    while time.monotonic() < until:
        with db.tx() as tx:
            stage = workspace.get_stage(tx, WHO, stage_id)
        if stage["status"] in ("SUCCEEDED", "FAILED_FINAL", "QUARANTINED", "CANCELLED"):
            return stage
        time.sleep(0.02)
    raise TimeoutError(stage_id)


def killed_worker(db: Database, url: str, dataset_id: str) -> dict[str, Any]:
    with db.tx() as tx:
        planned = workspace.create_experiment(tx, WHO, dataset_id, {"features": "words", "l2": 1e-3}, 0)  # fmt: skip
        slow = workspace.add_stage(tx, WHO, planned["experiment_id"], "doubtful", {"shown": 5})
    first = start(url)
    while True:
        with db.tx() as tx:
            if workspace.get_stage(tx, WHO, slow["stage_id"])["status"] in ("LEASED", "RUNNING"):
                break
    first.send_signal(signal.SIGKILL)
    first.wait()
    killed = time.monotonic()
    second = start(url)
    done = finish(db, slow["stage_id"])
    second.terminate()
    second.wait()
    return {"status": done["status"], "attempts": done["attempts"],
            "seconds_from_kill_to_result": round(time.monotonic() - killed, 1)}  # fmt: skip


def steady(db: Database, url: str, dataset_id: str) -> dict[str, Any]:
    worker = start(url)
    memory, seconds, failures = [], [], 0
    until = time.monotonic() + STEADY_SECONDS
    while time.monotonic() < until:
        began = time.monotonic()
        with db.tx() as tx:
            planned = workspace.create_experiment(tx, WHO, dataset_id, {"features": "words", "l2": 0.1}, 0)  # fmt: skip
        finish(db, planned["stage_id"])
        with db.tx() as tx:
            stage = workspace.add_stage(tx, WHO, planned["experiment_id"], "investigate", INVESTIGATE)  # fmt: skip
        failures += finish(db, stage["stage_id"])["status"] != "SUCCEEDED"
        seconds.append(time.monotonic() - began)
        memory.append(resident_mib(worker.pid))
    worker.terminate()
    worker.wait()
    cuts = quantiles(seconds, n=20)
    third = len(memory) // 3
    return {"experiments": len(seconds), "failures": failures,
            "seconds_p50": round(cuts[9], 3), "seconds_p95": round(cuts[18], 3),
            "worker_mib_middle_third": round(sum(memory[third:2 * third]) / third, 1),
            "worker_mib_last_third": round(sum(memory[2 * third:]) / len(memory[2 * third:]), 1)}  # fmt: skip


def main() -> None:
    admin = database_url()
    url = make_conninfo(admin, dbname=NAME)
    with psycopg.connect(admin, autocommit=True) as server:
        server.execute(f"CREATE DATABASE {NAME}")
        try:
            with psycopg.connect(url, row_factory=dict_row) as owner:
                migrate(owner)
                owner.execute("INSERT INTO tenants (tenant_id) VALUES ('bench')")
            db = Database(url, size=4)
            with db.tx() as tx:
                stored = workspace.add_dataset(tx, WHO, datasets.load_file("examples/questions.csv"))  # fmt: skip
            result = {
                "lease_seconds": 60, "records": stored["summary"]["records"],
                "killed_worker": killed_worker(db, url, stored["dataset_id"]),
                "steady": steady(db, url, stored["dataset_id"]),
                "load_average": os.getloadavg()[0], "cpus": os.cpu_count(),
            }  # fmt: skip
            db.close()
        finally:
            server.execute(f"DROP DATABASE {NAME} WITH (FORCE)")
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    if sys.argv[1:2] == ["work"]:
        work(sys.argv[2])
    else:
        main()
