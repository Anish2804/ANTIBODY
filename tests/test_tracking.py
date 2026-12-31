"""The MLflow copy is idempotent and follows the release ledger."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from antibody.domain.manifest import Bundle
from antibody.ml import tracking
from antibody.services import intake, releases
from antibody.store.db import Database

pytestmark = pytest.mark.db


def bundle(**changes: str | None) -> Bundle:
    fields = {
        "base_sha256": "b", "adapter_path": "a", "adapter_sha256": "s", "prompt": "json_v1",
        "corpus_revision": "c", "retriever": "effective", "parser": "strict", "tool": "deadline_v1",
    }  # fmt: skip
    return Bundle.model_validate(fields | changes)


def test_copy_is_idempotent_and_alias_follows_deployment(
    db: Database, tenant: str, tmp_path: Path
) -> None:
    arm = tmp_path / "experiment/seed-0/faulty"
    arm.mkdir(parents=True)
    (arm / "train.json").write_text(json.dumps({
        "config": {"rank": 8}, "losses": [2.0, 1.0], "seconds": 3.0, "base": "b",
        "dataset_sha256": "d", "torch": "t"}))  # fmt: skip
    (arm / "lockbox.json").write_text(
        json.dumps({"cases": {"a": {"correct": True}, "b": {"correct": False}}})
    )
    store = tracking.client(tmp_path)
    assert [tracking.record_runs(store, tmp_path) for _ in range(2)] == [1, 0]
    experiment = store.get_experiment_by_name(tracking.EXPERIMENT)
    assert experiment is not None
    (run,) = store.search_runs([experiment.experiment_id])
    assert run.data.metrics["lockbox_accuracy"] == 0.5
    assert [m.value for m in store.get_metric_history(run.info.run_id, "loss")] == [2.0, 1.0]

    def stable() -> str:
        with db.tx() as tx:
            tracking.mirror_registry(store, tx, tmp_path)
        version = store.get_model_version_by_alias(tracking.MODEL, f"stable-{tenant}")
        return str(version.tags["bundle_digest"])

    with db.tx() as tx:
        first = intake.save_bundle(tx, tenant, bundle())
        second = intake.save_bundle(tx, tenant, bundle(adapter_path=None, adapter_sha256=None))
        releases.initialize(tx, tenant, first)
    assert stable() == first
    with db.tx() as tx:
        tx.execute(
            "UPDATE deployments SET stable_digest = %s WHERE tenant_id = %s", (second, tenant)
        )
    assert stable() == second
    versions = store.search_model_versions(f"name = '{tracking.MODEL}'")
    recorded = [v.tags["bundle_digest"] for v in versions]
    assert (recorded.count(first), recorded.count(second)) == (1, 1)
