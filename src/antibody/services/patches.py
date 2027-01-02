"""Reviewed changes to training data or to a bundle's configuration."""

from __future__ import annotations

import hashlib
import itertools
import json
from collections import defaultdict
from collections.abc import Sequence
from typing import Any, Literal

from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from antibody.domain import lifecycle
from antibody.domain.access import Principal
from antibody.domain.manifest import Bundle, canonical_digest
from antibody.evals.scoring import parse_answer
from antibody.services.conduct import require_capacity
from antibody.services.errors import Conflict, Invalid, NotFound, Stale
from antibody.services.intake import load_bundle, save_bundle
from antibody.services.ledger import audit, emit, move_incident, new_id
from antibody.store.db import Row, Tx, one
from antibody.workbench.datasets import normalize

APPROVAL_HOURS = 72


class PatchItem(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    operation: Literal["ADD", "EXCLUDE", "REPLACE"]
    example_id: str = Field(pattern=r"^ex_[0-9a-f]{12}$")
    original_sha256: str | None = None
    new_prompt: str | None = Field(default=None, max_length=2000)
    new_answer: str | None = Field(default=None, max_length=1000)
    evidence: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def _shape(self) -> PatchItem:
        if (self.operation == "ADD") != (self.original_sha256 is None):
            raise ValueError("original_sha256 is required except for ADD")
        if (self.operation == "EXCLUDE") != (self.new_answer is None):
            raise ValueError("new_answer is required except for EXCLUDE")
        if (self.operation == "ADD") != (self.new_prompt is not None):
            raise ValueError("new_prompt is only for ADD")
        return self


def record_sha256(prompt: str, answer: str) -> str:
    return hashlib.sha256(f"{prompt}\x00{answer}".encode()).hexdigest()


def merge_equivalent(candidates: list[Row]) -> list[Row]:
    """One line for records that differ only in spacing or letter case; the copies are named in it."""
    first: dict[tuple[str, str], Row] = {}
    for item in candidates:
        kept = first.setdefault((normalize(item["prompt"]), item["answer"]), item)
        if kept is item:
            item["copies"] = []
        else:
            kept["copies"].append(
                {k: item[k] for k in ("example_id", "harm_rank", "record_sha256")}
            )
    return list(first.values())


def dataset_head(tx: Tx, tenant: str) -> str:
    """The one revision without a child. Applying always extends the head, so history is linear."""
    row = one(
        tx,
        "SELECT d.revision FROM datasets d WHERE d.tenant_id = %s AND NOT EXISTS (SELECT 1 FROM "
        "datasets c WHERE c.tenant_id = d.tenant_id AND c.parent_revision = d.revision)",
        tenant,
    )
    if row is None:
        raise NotFound("DATASET_NOT_FOUND")
    return str(row["revision"])


def members(tx: Tx, tenant: str, revision: str) -> dict[str, Row]:
    rows = tx.execute(
        "SELECT e.example_id, e.example_revision, e.task, e.prompt, e.answer "
        "FROM dataset_members m JOIN examples e USING (tenant_id, example_id, example_revision) "
        "WHERE m.tenant_id = %s AND m.revision = %s ORDER BY e.example_id",
        (tenant, revision),
    ).fetchall()
    return {row["example_id"]: row for row in rows}


def import_dataset(
    tx: Tx, tenant: str, records: Sequence[tuple[str, str, str, str]], *,
    licence: str | None = None, origin: str | None = None, groups: Sequence[str] = (),
) -> str:  # fmt: skip
    """Store (example_id, task, prompt, answer) records as the root revision.

    ``groups`` names the scenario of each record, which decides the side of a split it belongs to.
    """
    revision = "ds_" + canonical_digest([list(r) for r in records])[:16]
    tx.execute(
        "INSERT INTO datasets (tenant_id, revision, record_count, licence, origin) "
        "VALUES (%s, %s, %s, %s, %s)",
        (tenant, revision, len(records), licence, origin),
    )
    with tx.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO examples VALUES (%s, %s, 1, %s, %s, %s, %s)",
            [
                (tenant, *record, group)
                for record, group in zip(
                    records, groups or itertools.repeat(None, len(records)), strict=True
                )
            ],
        )
        cursor.executemany(
            "INSERT INTO dataset_members VALUES (%s, %s, %s, 1)",
            [(tenant, revision, record[0]) for record in records],
        )
    return revision


def _check_items(current: dict[str, Row], items: Sequence[PatchItem]) -> None:
    if len({i.example_id for i in items}) != len(items):
        raise Invalid("DUPLICATE_ITEM", "one operation per record")
    prompts = {row["prompt"] for row in current.values()}
    for item in items:
        row = current.get(item.example_id)
        if item.operation == "ADD":
            if row is not None or item.new_prompt in prompts:
                raise Conflict("RECORD_EXISTS", item.example_id)
            task = "policy" if (item.new_prompt or "").startswith("Task: policy\n") else "extract"
        else:
            if row is None:
                raise Conflict("RECORD_NOT_IN_PARENT", item.example_id)
            if record_sha256(row["prompt"], row["answer"]) != item.original_sha256:
                raise Stale("RECORD_CHANGED", item.example_id)
            task = row["task"]
        if item.new_answer is not None and parse_answer(task, item.new_answer) is None:
            raise Invalid("ANSWER_SCHEMA", item.example_id)


def preview(tx: Tx, tenant: str, patch_id: str) -> dict[str, Any]:
    """What a reviewer should see beside a label change: old labels, conflicts and likely cost."""
    patch = one(
        tx, "SELECT * FROM patches WHERE tenant_id = %s AND patch_id = %s", tenant, patch_id
    )
    if patch is None:
        raise NotFound("PATCH_NOT_FOUND")
    shown = {k: patch[k] for k in ("patch_id", "kind", "status", "digest", "parent_revision")}
    if patch["kind"] != "dataset":
        parent = load_bundle(tx, tenant, patch["parent_revision"]).model_dump()
        before = {name: parent[name] for name in patch["changes"]}
        return {**shown, "before": before, "after": patch["changes"]}
    current = members(tx, tenant, patch["parent_revision"])
    by_text: dict[str, list[Row]] = defaultdict(list)
    for row in current.values():
        by_text[normalize(row["prompt"])].append(row)
    changed = {item["example_id"] for item in patch["changes"]}
    items, conflicts = [], []
    for item in patch["changes"]:
        old = current.get(item["example_id"])
        prompt = item["new_prompt"] or (old["prompt"] if old else "")
        items.append({"example_id": item["example_id"], "operation": item["operation"],
                      "prompt": prompt, "old_answer": old["answer"] if old else None,
                      "new_answer": item["new_answer"]})  # fmt: skip
        if item["new_answer"] is not None:
            conflicts += [
                {"example_id": item["example_id"], "other": other["example_id"],
                 "other_answer": other["answer"]}
                for other in by_text[normalize(prompt)]
                if other["example_id"] not in changed and other["answer"] != item["new_answer"]
            ]  # fmt: skip
    waiting = tx.execute(
        "SELECT DISTINCT p.patch_id FROM patches p JOIN patch_items i USING (tenant_id, patch_id) "
        "WHERE p.tenant_id = %s AND p.patch_id <> %s AND p.status IN ('SUBMITTED', 'APPROVED') "
        "AND i.example_id = ANY(%s) ORDER BY 1",
        (tenant, patch_id, list(changed)),
    ).fetchall()
    cost = one(
        tx,
        "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY (result->>'elapsed_seconds')::float8 "
        "/ nullif((result->>'records')::float8, 0)) AS seconds, count(*) AS runs FROM jobs "
        "WHERE tenant_id = %s AND kind = 'training' AND status = 'SUCCEEDED' "
        "AND result ? 'elapsed_seconds'",
        tenant,
    )
    assert cost is not None
    return {
        **shown, "items": items, "conflicts": conflicts,
        "also_changed_by": [r["patch_id"] for r in waiting], "records": len(current),
        "retraining": {
            "seconds": round(cost["seconds"] * len(current)) if cost["seconds"] else None,
            "measured_runs": cost["runs"],
        },
    }  # fmt: skip


def mark_reviewed(tx: Tx, tenant: str, incidents: Sequence[str]) -> None:
    """A person has read a diagnosis once they act on it."""
    tx.execute(
        "UPDATE diagnoses SET status = 'REVIEWED' WHERE tenant_id = %s AND incident_id = ANY(%s) "
        "AND status = 'SCORED'",
        (tenant, list(incidents)),
    )


def _insert(
    tx: Tx, who: Principal, incidents: Sequence[str], kind: str, parent: str, changes: Any
) -> dict[str, Any]:
    # One order for every patch, so two pooled patches cannot deadlock.
    for incident_id in sorted(incidents):
        incident = one(
            tx, "SELECT status FROM incidents WHERE tenant_id = %s AND incident_id = %s FOR UPDATE",
            who.tenant_id, incident_id,
        )  # fmt: skip
        if incident is None:
            raise NotFound("INCIDENT_NOT_FOUND")
        if incident["status"] not in ("DIAGNOSED", "REPAIR_PENDING"):
            raise Conflict("INCIDENT_NOT_DIAGNOSED", incident["status"])
        if incident["status"] == "DIAGNOSED":
            move_incident(tx, who.tenant_id, incident_id, "REPAIR_PENDING")
    mark_reviewed(tx, who.tenant_id, incidents)
    digest = canonical_digest({"kind": kind, "parent": parent, "changes": changes})
    patch_id = new_id("pat")
    tx.execute(
        "INSERT INTO patches (tenant_id, patch_id, incident_id, kind, parent_revision, digest, "
        "status, author, changes, expires_at) VALUES (%s, %s, %s, %s, %s, %s, 'SUBMITTED', %s, %s,"
        " now() + make_interval(hours => %s))",
        (
            who.tenant_id, patch_id, incidents[0], kind, parent, digest, who.principal_id,
            Jsonb(changes), APPROVAL_HOURS,
        ),
    )  # fmt: skip
    with tx.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO patch_incidents VALUES (%s, %s, %s)",
            [(who.tenant_id, patch_id, incident_id) for incident_id in incidents],
        )
    emit(tx, who.tenant_id, "patch", patch_id, "patch.submitted", digest=digest)
    audit(tx, who, "patch.submitted", patch_id, digest=digest, parent=parent)
    return {"patch_id": patch_id, "digest": digest, "status": "SUBMITTED", "parent": parent,
            "changes": changes}  # fmt: skip


def _taught(tx: Tx, tenant: str, incidents: Sequence[str], known: set[str]) -> list[PatchItem]:
    """The adjudicated answer of each learned failure, phrased as the prompt that produced it."""
    rows = tx.execute(
        "SELECT DISTINCT ON (i.incident_id) i.incident_id, i.reference->'parsed' AS parsed, "
        "d.reproduction->>'learned_prompt' AS prompt FROM incidents i "
        "JOIN diagnoses d USING (tenant_id, incident_id) JOIN jobs j USING (tenant_id, job_id) "
        "WHERE i.tenant_id = %s "
        "AND i.incident_id = ANY(%s) AND d.reproduction->>'verdict' = 'LEARNED' "
        # Text that must be deletable cannot become a training record.
        "AND NOT EXISTS (SELECT FROM feedback f WHERE f.tenant_id = i.tenant_id "
        "AND f.incident_id = i.incident_id AND f.personal) AND i.text_removed_at IS NULL "
        "ORDER BY i.incident_id, j.created_at DESC",
        (tenant, list(incidents)),
    ).fetchall()
    made: dict[str, PatchItem] = {}
    for row in rows:
        if row["parsed"] is None or row["prompt"] in known:
            continue
        identity = hashlib.sha256(row["prompt"].encode()).hexdigest()[:12]
        made[row["prompt"]] = PatchItem(
            operation="ADD", example_id=f"ex_{identity}", new_prompt=row["prompt"],
            new_answer=json.dumps(row["parsed"], separators=(",", ":"), ensure_ascii=False),
            evidence=f"Adjudicated answer of {row['incident_id']}",
        )  # fmt: skip
    return list(made.values())


def propose_dataset_patch(
    tx: Tx, who: Principal, incident_id: str, parent: str, items: Sequence[PatchItem],
    *, pooled_with: Sequence[str] = (), teach_answers: bool = False,
) -> dict[str, Any]:  # fmt: skip
    incidents = list(dict.fromkeys([incident_id, *pooled_with]))
    current = members(tx, who.tenant_id, parent)
    if teach_answers:
        known = {row["prompt"] for row in current.values()}
        items = [*items, *_taught(tx, who.tenant_id, incidents, known)]
    if not items:
        raise Invalid("EMPTY_PATCH")
    if parent != dataset_head(tx, who.tenant_id):
        raise Stale("PARENT_NOT_CURRENT")
    _check_items(current, items)
    created = _insert(tx, who, incidents, "dataset", parent, [i.model_dump() for i in items])
    with tx.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO patch_items (tenant_id, patch_id, example_id, operation, original_sha256,"
            " new_prompt, new_answer, evidence) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            [
                (who.tenant_id, created["patch_id"], i.example_id, i.operation, i.original_sha256,
                 i.new_prompt, i.new_answer, i.evidence)
                for i in items
            ],
        )  # fmt: skip
    return created


def propose_configuration_patch(
    tx: Tx, who: Principal, incident_id: str, parent: str, changes: dict[str, Any]
) -> dict[str, Any]:
    if parent != _stable_digest(tx, who.tenant_id):
        raise Stale("PARENT_NOT_CURRENT")
    allowed = {"corpus_revision", "retriever", "prompt", "parser", "tool", "adapter_scale"}
    if not changes or not changes.keys() <= allowed:
        raise Invalid("UNSUPPORTED_CHANGE", ", ".join(sorted(changes.keys() - allowed)))
    bundle = load_bundle(tx, who.tenant_id, parent)
    try:
        patched = Bundle.model_validate({**bundle.model_dump(), **changes})
    except ValidationError as error:
        raise Invalid("INVALID_CHANGE", str(error.errors()[0]["loc"])) from None
    if patched.digest == parent:
        raise Invalid("EMPTY_PATCH")
    return _insert(tx, who, [incident_id], "configuration", parent, changes)


def _stable_digest(tx: Tx, tenant: str) -> str:
    row = one(tx, "SELECT stable_digest FROM deployments WHERE tenant_id = %s", tenant)
    if row is None:
        raise NotFound("DEPLOYMENT_NOT_FOUND")
    return str(row["stable_digest"])


def _locked(tx: Tx, tenant: str, patch_id: str) -> Row:
    """Lock the patch and refuse it if it expired or its parent moved."""
    # Serializes apply per tenant, so two approved patches cannot both extend one parent.
    tx.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 727002))", (tenant,))
    patch = one(
        tx,
        "SELECT *, expires_at < now() AS expired FROM patches "
        "WHERE tenant_id = %s AND patch_id = %s FOR UPDATE",
        tenant, patch_id,
    )  # fmt: skip
    if patch is None:
        raise NotFound("PATCH_NOT_FOUND")
    return patch


def _set_status(tx: Tx, tenant: str, patch: Row, target: str) -> None:
    lifecycle.require("patch", patch["status"], target)
    tx.execute(
        "UPDATE patches SET status = %s WHERE tenant_id = %s AND patch_id = %s",
        (target, tenant, patch["patch_id"]),
    )
    emit(tx, tenant, "patch", patch["patch_id"], f"patch.{target.lower()}")


def refuse_reason(tx: Tx, tenant: str, patch: Row) -> str | None:
    """STALE or EXPIRED when the patch can no longer be reviewed or applied."""
    if patch["expired"]:
        return "EXPIRED"
    current = dataset_head(tx, tenant) if patch["kind"] == "dataset" else _stable_digest(tx, tenant)
    return "STALE" if current != patch["parent_revision"] else None


def review(
    tx: Tx, who: Principal, patch_id: str, digest: str, decision: str, statement: str
) -> dict[str, Any]:
    """Returns the new status. STALE and EXPIRED are recorded outcomes, not errors."""
    require_capacity(tx, who)
    patch = _locked(tx, who.tenant_id, patch_id)
    if patch["author"] == who.principal_id:
        raise Conflict("SELF_REVIEW", "the author cannot review this patch")
    if patch["digest"] != digest:
        raise Stale("DIGEST_MISMATCH", "review refers to different content")
    if patch["status"] != "SUBMITTED":
        raise Conflict("PATCH_NOT_REVIEWABLE", patch["status"])
    if (refused := refuse_reason(tx, who.tenant_id, patch)) is not None:
        _set_status(tx, who.tenant_id, patch, refused)
        return {"patch_id": patch_id, "status": refused}
    tx.execute(
        "INSERT INTO patch_reviews (tenant_id, patch_id, principal_id, digest, decision, "
        "statement) VALUES (%s, %s, %s, %s, %s, %s)",
        (who.tenant_id, patch_id, who.principal_id, digest, decision, statement),
    )
    target = "APPROVED" if decision == "APPROVE" else "REJECTED"
    _set_status(tx, who.tenant_id, patch, target)
    audit(tx, who, "patch.reviewed", patch_id, decision=decision, digest=digest)
    return {"patch_id": patch_id, "status": target}


def apply(tx: Tx, who: Principal, patch_id: str) -> dict[str, Any]:
    """Build the immutable result: a child dataset revision, or a configuration candidate."""
    patch = _locked(tx, who.tenant_id, patch_id)
    if patch["status"] == "APPLIED":
        return {"patch_id": patch_id, "status": "APPLIED", "result": patch["result_revision"]}
    if patch["status"] != "APPROVED":
        raise Conflict("PATCH_NOT_APPROVED", patch["status"])
    if (refused := refuse_reason(tx, who.tenant_id, patch)) is not None:
        _set_status(tx, who.tenant_id, patch, refused)
        return {"patch_id": patch_id, "status": refused, "result": None}
    if patch["kind"] == "dataset":
        result = _apply_dataset(tx, who.tenant_id, patch)
    else:
        parent = load_bundle(tx, who.tenant_id, patch["parent_revision"])
        bundle = Bundle.model_validate({**parent.model_dump(), **patch["changes"]})
        result = create_candidate(tx, who.tenant_id, bundle, parent.digest, "configuration")
    _set_status(tx, who.tenant_id, patch, "APPLIED")
    tx.execute(
        "UPDATE patches SET result_revision = %s WHERE tenant_id = %s AND patch_id = %s",
        (result, who.tenant_id, patch_id),
    )
    audit(tx, who, "patch.applied", patch_id, result=result)
    return {"patch_id": patch_id, "status": "APPLIED", "result": result}


def _apply_dataset(tx: Tx, tenant: str, patch: Row) -> str:
    current = members(tx, tenant, patch["parent_revision"])
    items = [PatchItem.model_validate(i) for i in patch["changes"]]
    _check_items(current, items)
    versions = {k: row["example_revision"] for k, row in current.items()}
    for item in items:
        if item.operation == "EXCLUDE":
            del versions[item.example_id]
            continue
        row = current.get(item.example_id)
        prompt = item.new_prompt if row is None else row["prompt"]
        assert prompt is not None
        task = prompt.split("\n", 1)[0].removeprefix("Task: ")
        # An example excluded earlier may return, so the next revision comes from the full history.
        latest = one(
            tx, "SELECT max(example_revision) AS n, max(split_group) AS grouping FROM examples WHERE tenant_id = %s "
            "AND example_id = %s", tenant, item.example_id,
        )  # fmt: skip
        assert latest is not None
        versions[item.example_id] = (latest["n"] or 0) + 1
        tx.execute(
            "INSERT INTO examples VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                tenant,
                item.example_id,
                versions[item.example_id],
                task,
                prompt,
                item.new_answer,
                latest["grouping"],
            ),
        )
    revision = "ds_" + canonical_digest([patch["parent_revision"], patch["digest"]])[:16]
    tx.execute(
        "INSERT INTO datasets (tenant_id, revision, parent_revision, record_count, licence, origin) "
        "SELECT tenant_id, %s, revision, %s, licence, origin FROM datasets "
        "WHERE tenant_id = %s AND revision = %s",
        (revision, len(versions), tenant, patch["parent_revision"]),
    )
    with tx.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO dataset_members VALUES (%s, %s, %s, %s)",
            [(tenant, revision, k, v) for k, v in versions.items()],
        )
    return revision


def create_candidate(tx: Tx, tenant: str, bundle: Bundle, parent: str, kind: str) -> str:
    save_bundle(tx, tenant, bundle)
    candidate_id = new_id("cand")
    tx.execute(
        "INSERT INTO candidates (tenant_id, candidate_id, bundle_digest, parent_digest, kind, "
        "status) VALUES (%s, %s, %s, %s, %s, 'BUILT')",
        (tenant, candidate_id, bundle.digest, parent, kind),
    )
    emit(tx, tenant, "candidate", candidate_id, "candidate.built")
    return candidate_id
