"""Idempotent commands, the event outbox and the audit trail.

All three write through the caller's transaction, so a state change, its event and its audit
record commit together or not at all.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from contextvars import ContextVar
from typing import Any

from psycopg.types.json import Jsonb

from antibody import tracing
from antibody.domain import lifecycle
from antibody.domain.access import Principal
from antibody.domain.manifest import canonical_digest
from antibody.services.errors import Conflict
from antibody.store.db import Tx, one

# Set for each request and stored with the jobs it enqueues, so both processes log one identifier.
TRACE: ContextVar[str | None] = ContextVar("trace", default=None)


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def emit(
    tx: Tx, tenant: str, aggregate: str, aggregate_id: str, kind: str, revision: int = 1,
    **payload: Any,
) -> None:  # fmt: skip
    tx.execute(
        "INSERT INTO events (tenant_id, aggregate, aggregate_id, kind, revision, payload) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (tenant, aggregate, aggregate_id, kind, revision, Jsonb(payload)),
    )
    # Every change of state passes here, so a trace shows reviews, gates and rollouts as well.
    tracing.event(kind, aggregate=aggregate, aggregate_id=aggregate_id, revision=revision)


def audit(tx: Tx, who: Principal, action: str, subject: str, **detail: Any) -> None:
    tx.execute(
        "INSERT INTO audit (tenant_id, principal_id, action, subject, detail) "
        "VALUES (%s, %s, %s, %s, %s)",
        (who.tenant_id, who.principal_id, action, subject, Jsonb(detail)),
    )


def idempotent(
    tx: Tx, who: Principal, operation: str, key: str, payload: Any,
    action: Callable[[], tuple[int, dict[str, Any]]],
) -> tuple[int, dict[str, Any]]:  # fmt: skip
    """Run ``action`` once per key.

    A concurrent duplicate blocks on the primary key until the first transaction ends: it then
    replays the stored response, or runs the action itself if the first one rolled back.
    """
    digest = canonical_digest(payload)
    identity = (who.tenant_id, who.principal_id, operation, key)
    inserted = tx.execute(
        "INSERT INTO commands (tenant_id, principal_id, operation, idempotency_key, payload_sha256)"
        " VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
        (*identity, digest),
    ).rowcount
    if not inserted:
        stored = one(
            tx,
            "SELECT payload_sha256, status, response FROM commands WHERE tenant_id = %s "
            "AND principal_id = %s AND operation = %s AND idempotency_key = %s",
            *identity,
        )
        assert stored is not None
        if stored["payload_sha256"] != digest:
            raise Conflict("IDEMPOTENCY_KEY_REUSED", "key was used with a different payload")
        return stored["status"], stored["response"]
    status, response = action()
    tx.execute(
        "UPDATE commands SET status = %s, response = %s WHERE tenant_id = %s "
        "AND principal_id = %s AND operation = %s AND idempotency_key = %s",
        (status, Jsonb(response), *identity),
    )
    return status, response


def move_incident(tx: Tx, tenant: str, incident_id: str, target: str) -> None:
    """Advance an incident along its lifecycle under a row lock."""
    row = one(
        tx,
        "SELECT status, revision FROM incidents WHERE tenant_id = %s AND incident_id = %s "
        "FOR UPDATE",
        tenant, incident_id,
    )  # fmt: skip
    if row is None:
        raise LookupError(incident_id)
    try:
        lifecycle.require("incident", row["status"], target)
    except lifecycle.TransitionError as error:
        raise Conflict("INCIDENT_STATE", str(error)) from None
    tx.execute(
        "UPDATE incidents SET status = %s, revision = revision + 1 "
        "WHERE tenant_id = %s AND incident_id = %s",
        (target, tenant, incident_id),
    )
    emit(tx, tenant, "incident", incident_id, f"incident.{target.lower()}", row["revision"] + 1)
