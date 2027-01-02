"""Background worker: leases jobs, keeps the lease alive, publishes results behind the fence."""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import psycopg
from opentelemetry.trace import SpanKind
from prometheus_client import REGISTRY

from antibody import tracing
from antibody.domain.access import Principal
from antibody.services import conduct, jobs, monitoring, releases, telemetry, workspace
from antibody.services.errors import ServiceError
from antibody.services.investigation import Alive, Commit, Investigator
from antibody.store.db import Database

log = logging.getLogger("antibody.worker")

LEASE_SECONDS = 60.0
HEARTBEAT_SECONDS = 5.0
CONTROLLER = "system:release-controller"


class Worker:
    def __init__(self, name: str, db: Database, investigator: Investigator,
                 policy: releases.ReleasePolicy, job_seconds: Mapping[str, float]) -> None:  # fmt: skip
        self._name = name
        self._db = db
        self._investigator = investigator
        self._policy = policy
        self._job_seconds = job_seconds
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run_forever(self, idle_seconds: float = 1.0) -> None:
        while not self._stop.is_set():
            if not self.run_once():
                self._stop.wait(idle_seconds)

    def run_once(self) -> bool:
        """Reap, watch rollouts, then process at most one job. True if a job ran."""
        with self._db.tx() as tx:
            jobs.reap(tx)
        self.watch_rollouts()
        kinds = [*self._investigator.handlers, "evaluation"]
        with self._db.tx() as tx:
            held = jobs.lease(tx, self._name, LEASE_SECONDS, kinds)
        if held is None:
            return False
        self._process(held)
        return True

    def watch_rollouts(self) -> None:
        with self._db.tx() as tx:
            tenants = [r["tenant_id"] for r in tx.execute("SELECT tenant_id FROM deployments")]
        for tenant in tenants:
            controller = Principal(CONTROLLER, tenant, frozenset({"release_maintainer"}))
            with self._db.tx() as tx:
                releases.watch(tx, controller, self._policy.stage)
            with self._db.tx() as tx:
                monitoring.check_if_due(tx, tenant, self._policy.drift)
            with self._db.tx() as tx:
                conduct.check_if_due(tx, tenant, self._policy.conduct)
            with self._db.tx() as tx:
                open_recoveries = tx.execute(
                    "SELECT recovery_id FROM recoveries r JOIN deployments d USING (tenant_id) "
                    "WHERE r.tenant_id = %s AND r.verified_at IS NULL "
                    "AND d.generation = r.from_generation + 1 "
                    "AND (d.available OR r.retry_requested)",
                    (tenant,),
                ).fetchall()
            for row in open_recoveries:
                report = releases.verify_recovery(
                    self._db, tenant, row["recovery_id"], self._investigator.probe
                )
                if report["healthy"]:
                    log.info("recovery %s verified", row["recovery_id"])
                else:
                    log.error("recovery %s failed, service of tenant %s is closed: %s",
                              row["recovery_id"], tenant, report["error"] or report["failed"])  # fmt: skip

    def _process(self, held: jobs.Lease) -> None:
        lost: list[jobs.LeaseLost | jobs.Cancelled | jobs.TimeLimitReached] = []
        finished = threading.Event()

        latest: dict[str, Any] = {}

        def alive(**progress: Any) -> None:
            nonlocal latest
            if lost:
                raise lost[0]
            if progress:
                step = progress.get("stage") or progress.get("unit")
                if step != (latest.get("stage") or latest.get("unit")):
                    tracing.event("stage", step=str(step))
                latest = progress

        started = time.monotonic()
        limit = self._job_seconds.get(held.kind, math.inf)

        def beat() -> None:
            sent: dict[str, Any] = {}
            while not finished.wait(HEARTBEAT_SECONDS):
                news = latest
                try:
                    if time.monotonic() - started > limit:
                        # Failed from here, so that the user hears of it even if the work never yields.
                        reason = f"stopped at the time limit of {limit / 60:g} minutes for this kind of job"
                        with self._db.tx() as tx:
                            jobs.fail(tx, held, reason, retryable=False)
                        lost.append(jobs.TimeLimitReached(held.job_id))
                        return
                    with self._db.tx() as tx:
                        jobs.heartbeat(
                            tx, held, LEASE_SECONDS, progress=None if news is sent else news
                        )
                    sent = news
                except (jobs.LeaseLost, jobs.Cancelled) as reason:
                    lost.append(reason)
                    return
                except psycopg.Error:
                    # The lease outlives several missed beats, so a short outage costs nothing.
                    log.warning("job %s: heartbeat failed", held.job_id, exc_info=True)

        with self._db.tx() as tx:
            jobs.heartbeat(tx, held, LEASE_SECONDS)
        keeper = threading.Thread(target=beat, daemon=True)
        keeper.start()
        outcome = "failed"
        trace = held.payload.get("trace_id")
        log.info("trace=%s job %s: %s, attempt %d", trace, held.job_id, held.kind, held.attempts)
        try:
            with tracing.span(
                f"job {held.kind}", SpanKind.CONSUMER, held.payload, job_id=held.job_id,
                attempt=held.attempts, waited_seconds=held.waited_seconds,
            ):  # fmt: skip
                result, commit = self._execute(held, alive)
                result["elapsed_seconds"] = round(time.monotonic() - started, 3)
                with self._db.tx() as tx:
                    # Checks epoch and cancellation in the transaction that publishes the result.
                    jobs.heartbeat(tx, held, LEASE_SECONDS)
                    commit(tx)
                    jobs.succeed(tx, held, result)
            outcome = "succeeded"
        except (jobs.LeaseLost, jobs.TimeLimitReached):
            timed_out = any(isinstance(reason, jobs.TimeLimitReached) for reason in lost)
            outcome = "timed_out" if timed_out else "lease_lost"
            log.warning("job %s: %s, result discarded", held.job_id, outcome)
        except jobs.Cancelled:
            outcome = "cancelled"
            with self._db.tx() as tx:
                jobs.acknowledge_cancel(tx, held)
        except Exception as error:  # the worker must outlive any single job
            log.exception("job %s failed", held.job_id)
            permanent = isinstance(error, ServiceError | ValueError | FloatingPointError)
            message = f"{type(error).__name__}: {error}"
            try:
                with self._db.tx() as tx:
                    jobs.fail(tx, held, message, retryable=not permanent)
            except jobs.LeaseLost:
                log.warning("job %s: lease lost while failing", held.job_id)
        finally:
            finished.set()
            keeper.join()
            seconds = time.monotonic() - started
            telemetry.JOB_SECONDS.labels(held.kind, outcome).observe(seconds)
            log.info("trace=%s job %s: %s after %.1f s", trace, held.job_id, outcome, seconds)

    def _execute(self, held: jobs.Lease, alive: Alive) -> tuple[dict[str, Any], Commit]:
        if held.kind == "evaluation":
            return self._investigator.evaluate(held, alive), lambda _tx: None
        return self._investigator.handlers[held.kind](held, alive)


def build(name: str, url: str | Callable[[], str], artifacts: Path, policy_path: Path, base: Path, threads: int,
          job_seconds: Mapping[str, float], lab_encoder: Path | None = None) -> Worker:  # fmt: skip
    from antibody.assistant.runtime import LocalModel

    db = Database(url, "antibody_worker", size=4)
    evaluator = Database(url, "antibody_evaluator", size=2)
    policy = releases.load_policy(policy_path)
    REGISTRY.register(telemetry.StateCollector(db))
    model = LocalModel(artifacts, base, threads)
    investigator = Investigator(db, evaluator, model, artifacts, policy)
    investigator.handlers[workspace.JOB] = workspace.Workspace(
        db, lab_encoder, threads, base
    ).handle
    if missing := {*investigator.handlers, "evaluation"} - job_seconds.keys():
        raise ValueError(f"no time limit for {', '.join(sorted(missing))}")
    return Worker(name, db, investigator, policy, job_seconds)
