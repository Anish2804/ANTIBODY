"""Operational state read from the database on every scrape.

Totals cover all tenants, so no label identifies a tenant, user or record.
"""

from __future__ import annotations

from collections.abc import Iterator

from prometheus_client import Histogram
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector

from antibody.store.db import Database, one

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
    "antibody_shifted_tenants": (
        "Tenants whose latest check found a traffic shift",
        "SELECT count(*) AS value FROM (SELECT DISTINCT ON (tenant_id) shifted FROM drift_checks "
        "ORDER BY tenant_id, checked_at DESC) latest WHERE cardinality(shifted) > 0",
    ),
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
