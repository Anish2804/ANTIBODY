"""Removal of user text that nothing depends on. Runs as the database owner, never as the service.

An answer someone reported is evidence for an incident and possibly a permanent regression case, so
it stays. Everything else a user typed is deleted after the retention period or on request.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import psycopg

DEFAULT_DAYS = 90

_UNREPORTED = (
    "SELECT r.tenant_id, r.run_id FROM runs r WHERE {} AND NOT EXISTS (SELECT 1 FROM incidents i "
    "WHERE i.tenant_id = r.tenant_id AND i.run_id = r.run_id)"
)


def _delete_runs(owner: psycopg.Connection[Any], condition: str, values: tuple[Any, ...]) -> int:
    chosen = _UNREPORTED.format(condition)
    owner.execute(
        f"DELETE FROM shadow_results WHERE (tenant_id, run_id) IN ({chosen})",  # noqa: S608
        values,
    )
    return owner.execute(
        f"DELETE FROM runs WHERE (tenant_id, run_id) IN ({chosen})",  # noqa: S608
        values,
    ).rowcount


def expire(owner: psycopg.Connection[Any], days: int = DEFAULT_DAYS) -> dict[str, int]:
    """Delete what is older than ``days``: unreported answers, stored replies and login traces."""
    age = timedelta(days=days)
    return {
        "runs": _delete_runs(owner, "r.created_at < now() - %s", (age,)),
        "commands": owner.execute(
            "DELETE FROM commands WHERE created_at < now() - %s", (age,)
        ).rowcount,
        "login_failures": owner.execute(
            "DELETE FROM login_failures WHERE failed_at < now() - %s", (age,)
        ).rowcount,
        "sessions": owner.execute("DELETE FROM sessions WHERE expires_at < now()").rowcount,
    }


def erase(owner: psycopg.Connection[Any], tenant: str, principal: str) -> dict[str, int]:
    """Delete one person's answers and sessions. ``kept`` counts those an incident depends on."""
    person = (tenant, principal)
    removed = _delete_runs(owner, "r.tenant_id = %s AND r.principal_id = %s", person)
    for table in ("commands", "sessions"):
        owner.execute(
            f"DELETE FROM {table} WHERE tenant_id = %s AND principal_id = %s",  # noqa: S608
            person,
        )
    # Experiments and stages go with the dataset they were run on.
    datasets = owner.execute(
        "DELETE FROM lab_datasets WHERE tenant_id = %s AND created_by = %s", person
    ).rowcount
    kept = owner.execute(
        "SELECT count(*) FROM runs WHERE tenant_id = %s AND principal_id = %s", person
    ).fetchone()
    assert kept is not None
    return {
        "runs": removed,
        "datasets": datasets,
        "kept": int(kept["count"] if isinstance(kept, dict) else kept[0]),
    }
