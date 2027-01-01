"""Operational state read from the database, for Prometheus and for one tenant's console.

Scraped totals cover all tenants, so no label identifies a tenant, user or record.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from prometheus_client import Histogram
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector

from antibody.store.db import Database, Tx, one

JOB_SECONDS = Histogram(
    "antibody_job_seconds", "Job execution time", ("kind", "outcome"),
    buckets=(1, 5, 15, 60, 180, 600, 1800, 3600),
)  # fmt: skip

SINGLES = {
    "antibody_oldest_waiting_job_seconds": (
        "Age of the oldest job that could run now",
        "SELECT coalesce(max(extract(epoch FROM clock_timestamp() - available_at)), 0) AS value "
        "FROM jobs WHERE status IN ('QUEUED', 'FAILED_RETRYABLE') AND available_at <= now()",
    ),
    "antibody_closed_deployments": (
        "Deployments refusing traffic because a recovery is unverified",
        "SELECT count(*) AS value FROM deployments WHERE NOT available",
    ),
    "antibody_active_rollouts": (
        "Deployments with a candidate in shadow or canary",
        "SELECT count(*) AS value FROM deployments WHERE candidate_id IS NOT NULL",
    ),
    "antibody_candidate_share": (
        "Largest share of traffic that a candidate answers in any deployment",
        "SELECT coalesce(max(share), 0) AS value FROM deployments WHERE candidate_id IS NOT NULL",
    ),
    "antibody_answers_30d": (
        "Answers given in the last 30 days",
        "SELECT count(*) AS value FROM runs WHERE created_at > now() - interval '30 days'",
    ),
    "antibody_reports_30d": (
        "Reported answers of the last 30 days",
        "SELECT count(*) AS value FROM incidents i JOIN runs r USING (tenant_id, run_id) "
        "WHERE i.canonical_id IS NULL AND r.created_at > now() - interval '30 days'",
    ),
    "antibody_reports_without_verdict": (
        "Reported answers that nobody has judged yet",
        "SELECT count(*) AS value FROM incidents i WHERE i.canonical_id IS NULL AND NOT EXISTS "
        "(SELECT FROM truth_reviews t WHERE (t.tenant_id, t.incident_id) = (i.tenant_id, i.incident_id))",
    ),
    "antibody_shifted_tenants": (
        "Tenants whose latest check found a traffic shift",
        "SELECT count(*) AS value FROM (SELECT DISTINCT ON (tenant_id) shifted FROM drift_checks "
        "ORDER BY tenant_id, checked_at DESC) latest WHERE cardinality(shifted) > 0",
    ),
    "antibody_unusual_conduct_tenants": (
        "Tenants whose latest check found a person who stands out",
        "SELECT count(*) AS value FROM (SELECT DISTINCT ON (tenant_id) findings FROM "
        "conduct_checks ORDER BY tenant_id, checked_at DESC) latest "
        "WHERE jsonb_array_length(findings) > 0",
    ),
}


REPORT_DAYS = 30


def report_outcomes(tx: Tx, tenant: str) -> dict[str, Any] | None:
    """Counts, not a quality score: people choose what to report, and judgement comes later."""
    return one(
        tx,
        "SELECT count(*) AS answers, count(i.incident_id) AS reported, "
        "count(*) FILTER (WHERE t.verdict = 'CONFIRMED') AS confirmed, "
        "count(*) FILTER (WHERE t.verdict = 'INVALID_FEEDBACK') AS not_an_error, "
        "count(*) FILTER (WHERE t.verdict = 'DISPUTED') AS disputed, "
        "count(i.incident_id) FILTER (WHERE t.verdict IS NULL) AS waiting, "
        "percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM "
        "t.created_at - r.created_at))::float8 AS median_seconds_to_verdict, "
        "%s::int AS days "
        "FROM runs r LEFT JOIN incidents i ON i.tenant_id = r.tenant_id AND i.run_id = r.run_id "
        "AND i.canonical_id IS NULL LEFT JOIN LATERAL (SELECT verdict, created_at "
        "FROM truth_reviews v WHERE v.tenant_id = i.tenant_id AND v.incident_id = i.incident_id "
        "ORDER BY created_at DESC LIMIT 1) t ON true "
        "WHERE r.tenant_id = %s AND r.created_at > now() - make_interval(days => %s)",
        REPORT_DAYS, tenant, REPORT_DAYS,
    )  # fmt: skip


def tenant_health(tx: Tx, tenant: str) -> dict[str, Any]:
    waiting = one(
        tx,
        "SELECT count(*) AS jobs, coalesce(max(extract(epoch FROM clock_timestamp() - "
        "available_at)), 0)::float8 AS oldest_seconds FROM jobs WHERE tenant_id = %s "
        "AND status IN ('QUEUED', 'FAILED_RETRYABLE') AND available_at <= clock_timestamp()",
        tenant,
    )
    return {
        "waiting": waiting,
        "running": tx.execute(
            "SELECT job_id, kind, status, attempts, progress, created_at, "
            "extract(epoch FROM lease_until - clock_timestamp())::float8 AS lease_seconds "
            "FROM jobs WHERE tenant_id = %s AND lease_until IS NOT NULL ORDER BY created_at",
            (tenant,),
        ).fetchall(),
        "failed": tx.execute(
            "SELECT job_id, kind, status, attempts, error, finished_at FROM jobs "
            "WHERE tenant_id = %s AND status IN ('FAILED_FINAL', 'QUARANTINED') "
            "ORDER BY finished_at DESC NULLS LAST LIMIT 10",
            (tenant,),
        ).fetchall(),
        "traffic": one(
            tx,
            "SELECT shifted, checked_at FROM drift_checks WHERE tenant_id = %s "
            "ORDER BY checked_at DESC LIMIT 1",
            tenant,
        ),
        "reports": report_outcomes(tx, tenant),
    }


class StateCollector(Collector):
    def __init__(self, db: Database) -> None:
        self._db = db

    def describe(self) -> list[GaugeMetricFamily]:
        """Avoids a database query at registration time."""
        return []

    def collect(self) -> Iterator[GaugeMetricFamily]:
        with self._db.tx() as tx:
            jobs = GaugeMetricFamily("antibody_jobs", "Jobs by status", labels=("status",))
            for row in tx.execute("SELECT status, count(*) AS n FROM jobs GROUP BY 1").fetchall():
                jobs.add_metric((row["status"],), row["n"])
            yield jobs
            for name, (text, query) in SINGLES.items():
                single = one(tx, query)
                assert single is not None
                yield GaugeMetricFamily(name, text, value=float(single["value"]))
