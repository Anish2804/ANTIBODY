"""Scheduled shift checks on served traffic. An alert asks for review and changes nothing else."""

from __future__ import annotations

import unicodedata
from collections.abc import Callable
from dataclasses import asdict
from typing import Any

from psycopg.types.json import Jsonb

from antibody.domain.drift import DriftPolicy, compare
from antibody.services.ledger import emit, new_id
from antibody.store.db import Row, Tx, one


def _script(row: Row) -> str:
    letters = [c for c in row["input"]["text"] if c.isalpha()]
    if not letters:
        return "none"
    native = sum(unicodedata.name(c, "").startswith("DEVANAGARI") for c in letters)
    return "devanagari" if native * 2 > len(letters) else "other"


def _words(text: str) -> str:
    words = len(text.split())
    return next((f"<={limit}" for limit in (5, 10, 20, 40) if words <= limit), ">40")


def _source(row: Row) -> str:
    if row["task"] != "policy":
        return "not needed"
    return "found" if row["trace"].get("retrieved") else "missing"


# Kept apart on purpose: a change in what users ask is not a change in how well it is answered.
FEATURES: dict[str, tuple[str, Callable[[Row], str]]] = {
    "task": ("input", lambda r: str(r["task"])),
    "script": ("input", _script),
    "length": ("input", lambda r: _words(r["input"]["text"])),
    "result": ("outcome", lambda r: r["trace"]["error"] or "ANSWERED"),
    "source": ("outcome", _source),
    # A cut-off answer also fails to parse, so it counts as an error under ``result``.
    "answer_length": ("outcome", lambda r: _words(r["trace"].get("raw") or "")),
}


def check(tx: Tx, tenant: str, policy: DriftPolicy) -> dict[str, Any]:
    rows = tx.execute(
        "SELECT principal_id, task, input, trace, "
        "created_at >= now() - make_interval(hours => %(recent)s) AS recent FROM runs "
        "WHERE tenant_id = %(tenant)s AND cohort <> 'replay' "
        "AND created_at >= now() - make_interval(hours => %(recent)s + %(reference)s)",
        {"tenant": tenant, "recent": policy.window_hours, "reference": policy.reference_hours},
    ).fetchall()
    features = {}
    for name, (kind, feature) in FEATURES.items():
        split: dict[bool, list[tuple[str, str]]] = {True: [], False: []}
        for row in rows:
            split[row["recent"]].append((row["principal_id"], feature(row)))
        result = compare(split[False], split[True], policy, tests=len(FEATURES))
        features[name] = {"kind": kind, **asdict(result)}
    shifted = sorted(n for n, r in features.items() if r["verdict"] == "SHIFTED")
    previous = latest(tx, tenant)
    check_id = new_id("drf")
    tx.execute(
        "INSERT INTO drift_checks (tenant_id, check_id, shifted, report) VALUES (%s, %s, %s, %s)",
        (tenant, check_id, shifted, Jsonb(features)),
    )
    # One alert per change of state, not one per check while the shift lasts.
    if shifted != (previous["shifted"] if previous else []):
        kind = "drift.detected" if shifted else "drift.cleared"
        emit(tx, tenant, "drift", check_id, kind, shifted=shifted)
    return {"check_id": check_id, "shifted": shifted, "report": features}


def latest(tx: Tx, tenant: str) -> Row | None:
    return one(
        tx,
        "SELECT check_id, checked_at, shifted, report FROM drift_checks WHERE tenant_id = %s "
        "ORDER BY checked_at DESC LIMIT 1",
        tenant,
    )


def check_if_due(tx: Tx, tenant: str, policy: DriftPolicy, every_minutes: int = 60) -> bool:
    # Serializes workers, so two of them cannot both decide that a check is due.
    tx.execute("SELECT pg_advisory_xact_lock(hashtextextended('drift:' || %s, 0))", (tenant,))
    due = one(
        tx,
        "SELECT NOT EXISTS (SELECT 1 FROM drift_checks WHERE tenant_id = %s "
        "AND checked_at > now() - make_interval(mins => %s)) AS due",
        tenant, every_minutes,
    )  # fmt: skip
    if due is None or not due["due"]:
        return False
    check(tx, tenant, policy)
    return True
