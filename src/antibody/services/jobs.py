"""Durable job queue with leases, heartbeats and fencing epochs."""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any

from psycopg.types.json import Jsonb

from antibody import tracing
from antibody.services.errors import Conflict, NotFound
from antibody.services.ledger import TRACE, emit, new_id
from antibody.store.db import Tx, one

BACKOFF_BASE_SECONDS = 2.0
BACKOFF_CAP_SECONDS = 300.0


class LeaseLost(RuntimeError):
    """Another worker owns the job now. The holder must discard its result."""


class Cancelled(RuntimeError):
    pass


class TimeLimitReached(RuntimeError):
    """The attempt ran longer than its kind may. The job has already been failed."""


@dataclass(frozen=True, slots=True)
class Lease:
    tenant_id: str
    job_id: str
    kind: str
    payload: dict[str, Any]
    epoch: int
    attempts: int
    waited_seconds: float


def enqueue(tx: Tx, tenant: str, kind: str, payload: dict[str, Any]) -> str:
    job_id = new_id("job")
    tx.execute(
        "INSERT INTO jobs (tenant_id, job_id, kind, payload) VALUES (%s, %s, %s, %s)",
        (tenant, job_id, kind, Jsonb({**payload, "trace_id": TRACE.get(), **tracing.carrier()})),
    )
    emit(tx, tenant, "job", job_id, "job.queued", job_kind=kind)
    return job_id


def lease(tx: Tx, worker: str, seconds: float, kinds: list[str]) -> Lease | None:
    row = one(
        tx,
        """
        UPDATE jobs SET status = 'LEASED', worker = %s, epoch = epoch + 1, attempts = attempts + 1,
               lease_until = clock_timestamp() + make_interval(secs => %s)
        WHERE (tenant_id, job_id) = (
            SELECT tenant_id, job_id FROM jobs
            WHERE status IN ('QUEUED', 'FAILED_RETRYABLE') AND available_at <= clock_timestamp()
              AND kind = ANY(%s)
            ORDER BY available_at, job_id LIMIT 1 FOR UPDATE SKIP LOCKED)
        RETURNING tenant_id, job_id, kind, payload, epoch, attempts,
            extract(epoch FROM clock_timestamp() - available_at)::float8 AS waited_seconds
        """,
        worker, seconds, kinds,
    )  # fmt: skip
    if row is None:
        return None
    emit(tx, row["tenant_id"], "job", row["job_id"], "job.leased", row["epoch"])
    return Lease(**row)


def heartbeat(
    tx: Tx, held: Lease, seconds: float, *, status: str = "RUNNING",
    progress: dict[str, Any] | None = None,
) -> None:  # fmt: skip
    """Extend the lease, or raise if it was lost or cancellation was requested."""
    row = one(
        tx,
        """
        UPDATE jobs SET lease_until = clock_timestamp() + make_interval(secs => %s),
               status = CASE WHEN status = 'CANCEL_REQUESTED' THEN status ELSE %s END,
               progress = COALESCE(%s, progress)
        WHERE tenant_id = %s AND job_id = %s AND epoch = %s
          AND status IN ('LEASED', 'RUNNING', 'CHECKPOINTED', 'CANCEL_REQUESTED')
        RETURNING status
        """,
        seconds, status, Jsonb(progress) if progress is not None else None,
        held.tenant_id, held.job_id, held.epoch,
    )  # fmt: skip
    if row is None:
        raise LeaseLost(held.job_id)
    if row["status"] == "CANCEL_REQUESTED":
        raise Cancelled(held.job_id)
    if progress is not None:
        emit(tx, held.tenant_id, "job", held.job_id, "job.progress", held.epoch, **progress)


def _cancel_requested(tx: Tx, held: Lease) -> bool:
    """Locks the job, so a request that comes later waits for the caller's outcome."""
    row = one(
        tx, "SELECT status FROM jobs WHERE tenant_id = %s AND job_id = %s FOR UPDATE",
        held.tenant_id, held.job_id,
    )  # fmt: skip
    return row is not None and row["status"] == "CANCEL_REQUESTED"


def _finish(
    tx: Tx, held: Lease, status: str, *, result: Any = None, error: str | None = None,
    delay: float = 0.0,
) -> None:  # fmt: skip
    changed = tx.execute(
        """
        UPDATE jobs SET status = %s, result = %s, error = %s, lease_until = NULL, worker = NULL,
               available_at = clock_timestamp() + make_interval(secs => %s),
               finished_at = CASE WHEN %s = 'FAILED_RETRYABLE' THEN NULL ELSE clock_timestamp() END
        WHERE tenant_id = %s AND job_id = %s AND epoch = %s
          AND status IN ('LEASED', 'RUNNING', 'CHECKPOINTED', 'CANCEL_REQUESTED')
        """,
        (status, Jsonb(result) if result is not None else None, error, delay, status,
         held.tenant_id, held.job_id, held.epoch),
    ).rowcount  # fmt: skip
    if not changed:
        raise LeaseLost(held.job_id)
    emit(tx, held.tenant_id, "job", held.job_id, f"job.{status.lower()}", held.epoch, error=error)


def succeed(tx: Tx, held: Lease, result: dict[str, Any]) -> None:
    """Complete in the caller's transaction, so domain writes and completion are atomic."""
    if _cancel_requested(tx, held):
        raise Cancelled(held.job_id)
    _finish(tx, held, "SUCCEEDED", result=result)


def acknowledge_cancel(tx: Tx, held: Lease) -> None:
    _finish(tx, held, "CANCELLED")


def fail(tx: Tx, held: Lease, error: str, *, retryable: bool) -> str:
    row = one(
        tx, "SELECT max_attempts FROM jobs WHERE tenant_id = %s AND job_id = %s",
        held.tenant_id, held.job_id,
    )  # fmt: skip
    assert row is not None
    if not retryable:
        status, delay = "FAILED_FINAL", 0.0
    elif _cancel_requested(tx, held):
        # A retry would start work that somebody has stopped.
        status, delay = "CANCELLED", 0.0
    elif held.attempts >= row["max_attempts"]:
        status, delay = "QUARANTINED", 0.0
    else:
        ceiling = min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * 2 ** (held.attempts - 1))
        status, delay = "FAILED_RETRYABLE", random.uniform(ceiling / 2, ceiling)
    _finish(tx, held, status, error=error[:2000], delay=delay)
    return status


def reap(tx: Tx) -> int:
    """Return expired leases to the queue. The epoch check fences off their old holders.

    Every worker reaps. Waiting for a job that another one holds could deadlock two of them, so such a job is left for
    the next round.
    """
    rows = tx.execute(
        """
        UPDATE jobs SET worker = NULL, lease_until = NULL, error = 'lease expired',
               status = CASE WHEN status = 'CANCEL_REQUESTED' THEN 'CANCELLED'
                             WHEN attempts >= max_attempts THEN 'QUARANTINED'
                             ELSE 'FAILED_RETRYABLE' END,
               available_at = clock_timestamp()
        WHERE (tenant_id, job_id) IN (
            SELECT tenant_id, job_id FROM jobs
            WHERE status IN ('LEASED', 'RUNNING', 'CHECKPOINTED', 'CANCEL_REQUESTED')
              AND lease_until < clock_timestamp()
            FOR UPDATE SKIP LOCKED)
        RETURNING tenant_id, job_id, status, epoch
        """
    ).fetchall()
    for row in rows:
        kind = f"job.{row['status'].lower()}"
        emit(tx, row["tenant_id"], "job", row["job_id"], kind, row["epoch"], error="lease expired")
    return len(rows)


def cancel(tx: Tx, tenant: str, job_id: str) -> str:
    row = one(
        tx, "SELECT status FROM jobs WHERE tenant_id = %s AND job_id = %s FOR UPDATE",
        tenant, job_id,
    )  # fmt: skip
    if row is None:
        raise NotFound("JOB_NOT_FOUND")
    current = row["status"]
    if current in ("CANCELLED", "CANCEL_REQUESTED"):
        return str(current)
    if current in ("QUEUED", "FAILED_RETRYABLE"):
        target = "CANCELLED"
    elif current in ("LEASED", "RUNNING", "CHECKPOINTED"):
        target = "CANCEL_REQUESTED"
    else:
        raise Conflict("JOB_FINISHED", f"job is {current}")
    tx.execute(
        "UPDATE jobs SET status = %s WHERE tenant_id = %s AND job_id = %s",
        (target, tenant, job_id),
    )
    emit(tx, tenant, "job", job_id, f"job.{target.lower()}")
    return target
