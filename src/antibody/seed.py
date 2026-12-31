"""Load a demonstration tenant from a finished experiment.

The deployed bundle is the adapter trained on the faulty dataset, so the tenant starts with a real
learned failure, its real training lineage and an older corpus revision with an outdated policy.
"""

from __future__ import annotations

import json
import secrets
import shutil
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

from antibody.assistant.pipeline import Document
from antibody.data.build import read_jsonl
from antibody.data.frames import Example
from antibody.domain.access import PERMISSIONS
from antibody.domain.manifest import Bundle
from antibody.ml.lm import BASE_SHA256
from antibody.ml.training import verify_checkpoint
from antibody.services import auth, patches, releases
from antibody.services.intake import save_bundle
from antibody.services.investigation import register_lineage
from antibody.store.db import Tx

TENANT = "demo"
CHANGEOVER = date(2026, 9, 1)

# Products absent from every training record.
CURRENT_POLICIES = (
    ("KB-201", "projector", "Customers may return a projector within 10 working days of delivery."
     " Opened packs are excluded.", "You have 30 days to return any projector."),
    ("KB-202", "treadmill", "The exchange window for a treadmill is 6 weeks. Sale items are excluded.",
     "The exchange window for a treadmill is 2 weeks."),
    ("KB-203", "telescope", "To cancel a telescope, contact us inside 48 hours.", None),
    ("KB-204", "wardrobe", "Wardrobe orders: return within 15 business days."
     " This does not cover made-to-order items.", None),
)  # fmt: skip


def corpora() -> dict[str, list[Document]]:
    """``2026-08`` predates the changeover and still presents the old text as open-ended."""
    start = date(2026, 1, 1)
    current: list[Document] = []
    stale: list[Document] = []
    for ref, product, body, previous in CURRENT_POLICIES:
        if previous is None:
            document = Document(f"{ref}@1", product, body, start, None)
            current.append(document)
            stale.append(document)
            continue
        current.append(Document(f"{ref}@1", product, previous, start, CHANGEOVER))
        current.append(Document(f"{ref}@2", product, body, CHANGEOVER, None))
        stale.append(Document(f"{ref}@1", product, previous, start, None))
    return {"2026-08": stale, "2026-09": current}


def _load_labels(tx: Tx, tenant: str, suite: str, rows: Sequence[Example]) -> None:
    with tx.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO evaluator.labels VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            [
                (tenant, suite, r.example_id, r.group, r.cohort, r.task, r.prompt, r.answer)
                for r in rows
            ],
        )


def publish_adapter(artifacts: Path, run: Path, name: str) -> list[dict[str, Any]]:
    """Copy every checkpoint of a training run into the artifact store and verify the copies."""
    report = json.loads((run / "train.json").read_text())
    marks = []
    for mark in report["checkpoints"]:
        step = f"step-{mark['step']:05d}"
        relative = Path("imported") / name / step
        if not (artifacts / relative).exists():
            shutil.copytree(run / "checkpoints" / step, artifacts / relative)
        verify_checkpoint(artifacts / relative)
        marks.append({**mark, "path": str(relative)})
    return marks


def seed(owner: Tx, home: Path, experiment_seed: int, tenant: str = TENANT) -> dict[str, str]:
    """Requires the owning database role. Returns one generated password per role account."""
    marks = publish_adapter(
        home / "artifacts", home / "experiment" / f"seed-{experiment_seed}" / "faulty",
        f"faulty-{experiment_seed}",
    )  # fmt: skip
    final = marks[-1]["path"]
    digest = verify_checkpoint(home / "artifacts" / final)["sha256"]["adapter.safetensors"]
    passwords = {role: secrets.token_urlsafe(18) for role in PERMISSIONS}
    for role, password in passwords.items():
        # Logins are unique across tenants.
        login = role if tenant == TENANT else f"{role}@{tenant}"
        auth.provision(owner, tenant, login, password, [role])
    for revision, documents in corpora().items():
        for d in documents:
            owner.execute(
                "INSERT INTO source_documents VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (tenant, revision, d.ref, d.product, d.body, d.effective_from, d.effective_to),
            )
    records = read_jsonl(home / "data" / "train_faulty.jsonl")
    dataset = patches.import_dataset(
        owner, tenant, [(r.example_id, r.task, r.prompt, r.answer) for r in records]
    )
    register_lineage(owner, tenant, digest, dataset, marks)
    _load_labels(owner, tenant, "lockbox", read_jsonl(home / "private" / "lockbox.jsonl"))
    _load_labels(owner, tenant, "retention", read_jsonl(home / "data" / "retention.jsonl"))
    bundle = Bundle(
        base_sha256=BASE_SHA256, adapter_path=final, adapter_sha256=digest, prompt="json_v1",
        corpus_revision="2026-08", retriever="product_scoped", parser="strict", tool="deadline_v2",
    )  # fmt: skip
    releases.initialize(owner, tenant, save_bundle(owner, tenant, bundle))
    return passwords
