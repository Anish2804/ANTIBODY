"""Time the service's hot queries on a large disposable database and flag scans of whole tables.

The real functions run unchanged; PostgreSQL's auto_explain reports the plan of every statement.
"""

from __future__ import annotations

import json
import os
import statistics
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

from antibody.domain.access import Principal
from antibody.services import intake, jobs, telemetry, views
from antibody.store.db import migrate
from scripts.pooled_repair import scratch_database

OUT = Path(__file__).parents[1] / "evidence/query-plans.json"
RUNS, INCIDENTS, JOBS, EVENTS, TENANTS = 200_000, 20_000, 50_000, 200_000, 20
REPEATS = 20

FILL = f"""
INSERT INTO tenants SELECT 't' || i FROM generate_series(0, {TENANTS - 1}) i;
INSERT INTO principals SELECT 'p' || i, 'login' || i, 'x' FROM generate_series(0, 999) i;
INSERT INTO memberships SELECT 't' || i % {TENANTS}, 'p' || i, '{{reporter}}'
  FROM generate_series(0, 999) i;
INSERT INTO bundles SELECT 't' || i, 'b', '{{}}' FROM generate_series(0, {TENANTS - 1}) i;
INSERT INTO runs SELECT 't' || i % {TENANTS}, 'r' || i, 'b', 'p' || i % 1000, 'policy',
  '{{"text": "How long do I have to return my lamp?"}}', '2026-10-05', 'stable', 'COMPLETED',
  '{{"parsed": null, "deadline": null}}', 'answer', now() - i * interval '30 seconds'
  FROM generate_series(1, {RUNS}) i;
INSERT INTO incidents (tenant_id, incident_id, run_id, status, severity, created_at)
  SELECT tenant_id, 'i' || run_id, run_id, 'VALIDATING', 'low', created_at
  FROM runs WHERE substr(run_id, 2)::int <= {INCIDENTS};
INSERT INTO feedback (tenant_id, feedback_id, incident_id, principal_id, reason)
  SELECT i.tenant_id, 'f' || i.incident_id, i.incident_id, r.principal_id, 'WRONG_DEADLINE'
  FROM incidents i JOIN runs r USING (tenant_id, run_id);
INSERT INTO jobs (tenant_id, job_id, kind, payload, status, finished_at)
  SELECT 't' || i % {TENANTS}, 'j' || i, 'diagnosis', '{{}}',
  CASE WHEN i <= 100 THEN 'QUEUED' ELSE 'SUCCEEDED' END, now() FROM generate_series(1, {JOBS}) i;
INSERT INTO events (tenant_id, aggregate, aggregate_id, kind, revision, payload)
  SELECT 't' || i % {TENANTS}, 'job', 'j' || i, 'job.leased', 1, '{{}}'
  FROM generate_series(1, {EVENTS}) i;
"""  # noqa: S608


def scans(plan: dict[str, Any]) -> list[tuple[str, int]]:
    found = [s for child in plan.get("Plans", []) for s in scans(child)]
    if plan["Node Type"] == "Seq Scan":
        found.append((plan["Relation Name"], int(plan["Actual Rows"] + plan.get(
            "Rows Removed by Filter", 0))))  # fmt: skip
    return found


def main() -> None:
    who = Principal("p1", "t1", frozenset({"reporter", "auditor", "ml_operator"}))
    calls: dict[str, Callable[[Any], Any]] = {
        "open one answer": lambda tx: intake.get_run(tx, who, "r1"),
        "inbox, first page": lambda tx: intake.list_incidents(
            tx, "t1", status=None, before=None, limit=50),
        "inbox, deep page": lambda tx: intake.list_incidents(
            tx, "t1", status=None, before=("2026-12-28T00:00:00+00:00", "i"), limit=50),
        "own reports": lambda tx: views.own_reports(tx, who),
        "lease a job": lambda tx: jobs.lease(tx, "w", 60, ["diagnosis"]),
        "health panel": lambda tx: telemetry.tenant_health(tx, "t1"),
        "events after a cursor": lambda tx: tx.execute(
            "SELECT * FROM events WHERE tenant_id = %s AND sequence > %s ORDER BY sequence LIMIT 100",
            ("t1", EVENTS - 5000)).fetchall(),
    }  # fmt: skip
    result: dict[str, Any] = {}
    with scratch_database(f"antibody_plans_{os.getpid()}") as url:
        with psycopg.connect(url, row_factory=dict_row) as owner:
            migrate(owner)
        with psycopg.connect(url, autocommit=True) as owner:
            owner.execute(FILL)
            owner.execute("VACUUM ANALYZE")
        with psycopg.connect(url, row_factory=dict_row) as tx:
            for name, call in calls.items():
                times = []
                for _ in range(REPEATS):
                    started = time.perf_counter()
                    call(tx)
                    times.append((time.perf_counter() - started) * 1000)
                    tx.rollback()
                notices: list[str] = []
                handler = lambda d, into=notices: into.append(d.message_primary or "")  # noqa: E731
                tx.add_notice_handler(handler)
                tx.execute("LOAD 'auto_explain'")
                tx.execute("SET LOCAL auto_explain.log_min_duration = 0")
                tx.execute("SET LOCAL auto_explain.log_analyze = on")
                tx.execute("SET LOCAL auto_explain.log_format = json")
                tx.execute("SET LOCAL client_min_messages = log")
                call(tx)
                tx.rollback()
                tx.remove_notice_handler(handler)
                plans = [json.loads(n[n.index("{") :])["Plan"] for n in notices if "{" in n]
                whole = sorted({s for plan in plans for s in scans(plan) if s[1] > 1000})
                result[name] = {
                    "median_ms": round(statistics.median(times), 2), "worst_ms": round(max(times), 2),
                    "statements": len(plans), "large_table_scans": whole,
                }  # fmt: skip
                print(name, json.dumps(result[name]), flush=True)
    OUT.write_text(json.dumps({
        "rows": {"runs": RUNS, "incidents": INCIDENTS, "jobs": JOBS, "events": EVENTS,
                 "tenants": TENANTS}, "repeats": REPEATS, "queries": result,
    }, indent=1) + "\n")  # fmt: skip


if __name__ == "__main__":
    main()
