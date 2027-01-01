"""One-way copy of training runs and released bundles into a local MLflow store.

Run files and PostgreSQL remain authoritative. The store can be deleted and rebuilt, and nothing
reads a release decision from it.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from mlflow.entities import Metric, Param, RunTag
from mlflow.tracking import MlflowClient

from antibody.store.db import Tx

EXPERIMENT = "antibody-repair"
LAB_EXPERIMENT = "antibody-lab"
MODEL = "support-assistant"


def client(home: Path) -> MlflowClient:
    home.mkdir(parents=True, exist_ok=True)
    uri = f"sqlite:///{(home / 'mlflow.db').resolve()}"
    return MlflowClient(tracking_uri=uri, registry_uri=uri)


def _experiment_id(store: MlflowClient, home: Path) -> str:
    found = store.get_experiment_by_name(EXPERIMENT)
    if found is not None:
        return str(found.experiment_id)
    return str(store.create_experiment(EXPERIMENT, (home / "mlruns").resolve().as_uri()))


def record_runs(store: MlflowClient, home: Path) -> int:
    """Copy every finished arm once. A run is identified by the digest of its files."""
    experiment = _experiment_id(store, home)
    added = 0
    for path in sorted((home / "experiment").glob("seed-*/*/train.json")):
        directory = path.parent
        files = [path, *sorted(f for f in directory.glob("*.json") if f != path)]
        digest = hashlib.sha256(b"".join(f.read_bytes() for f in files)).hexdigest()
        if store.search_runs([experiment], f"tags.source_sha256 = '{digest}'", max_results=1):
            continue
        report = json.loads(path.read_text())
        name = f"{directory.parent.name}/{directory.name}"
        run = store.create_run(experiment, run_name=name).info.run_id
        metrics = [Metric("loss", loss, 0, step + 1) for step, loss in enumerate(report["losses"])]
        metrics.append(Metric("train_seconds", report["seconds"], 0, 0))
        for file in files[1:]:
            cases = json.loads(file.read_text())["cases"].values()
            accuracy = sum(c["correct"] for c in cases) / len(cases)
            metrics.append(Metric(f"{file.stem}_accuracy", accuracy, 0, 0))
        store.log_batch(
            run, metrics,
            [Param(k, str(v)) for k, v in report["config"].items()],
            [RunTag(k, str(report[k])) for k in ("base", "dataset_sha256", "torch")]
            + [RunTag("source_sha256", digest), RunTag("arm", directory.name)],
        )  # fmt: skip
        store.set_terminated(run)
        added += 1
    return added


def mirror_registry(store: MlflowClient, tx: Tx, artifacts: Path) -> dict[str, Any]:
    """One model version per bundle, and one alias per tenant naming its stable bundle."""
    if not store.search_registered_models(f"name = '{MODEL}'"):
        store.create_registered_model(MODEL)
    versions = {
        v.tags["bundle_digest"]: v.version for v in store.search_model_versions(f"name = '{MODEL}'")
    }
    added = 0
    for row in tx.execute(
        "SELECT DISTINCT ON (digest) digest, content FROM bundles ORDER BY digest"
    ).fetchall():
        if row["digest"] in versions:
            continue
        tags = {"bundle_digest": row["digest"], "content": json.dumps(row["content"])}
        # A bundle without an adapter serves the pinned base model, which has no local artifact.
        adapter = row["content"]["adapter_path"]
        source = (artifacts / adapter if adapter else artifacts).resolve().as_uri()
        versions[row["digest"]] = store.create_model_version(MODEL, source, tags=tags).version
        added += 1
    aliases = {}
    for row in tx.execute("SELECT tenant_id, stable_digest FROM deployments").fetchall():
        alias = f"stable-{row['tenant_id']}"
        store.set_registered_model_alias(MODEL, alias, versions[row["stable_digest"]])
        aliases[alias] = versions[row["stable_digest"]]
    return {"added": added, "aliases": aliases}


def record_report(store: MlflowClient, home: Path, report: dict[str, Any], file: Path) -> bool:
    """Copy a report of the general engine, from any runtime. False if it is there already."""
    found = store.get_experiment_by_name(LAB_EXPERIMENT)
    location = (home / "mlruns").resolve().as_uri()
    experiment = str(
        found.experiment_id if found else store.create_experiment(LAB_EXPERIMENT, location)
    )
    digest = hashlib.sha256(file.read_bytes()).hexdigest()
    if store.search_runs([experiment], f"tags.source_sha256 = '{digest}'", max_results=1):
        return False
    run = store.create_run(experiment, run_name=report["dataset"]["name"]).info.run_id
    metrics = [Metric(f"test_{k}", v, 0, 0) for k, v in report["overview"]["test"].items()
               if isinstance(v, int | float)]  # fmt: skip
    for i, judged in enumerate(report["candidates"]):
        metrics.append(Metric("repaired_accuracy", judged["verdict"]["after"]["accuracy"], 0, i))
    store.log_batch(
        run, metrics, [Param(k, str(v)) for k, v in report["settings"].items()],
        [RunTag("source_sha256", digest), RunTag("runtime", report["runtime"]),
         RunTag("dataset_fingerprint", report["dataset"]["fingerprint"]),
         *(RunTag(f"outcome.{i}", c["verdict"]["outcome"]) for i, c in enumerate(report["candidates"]))],
    )  # fmt: skip
    store.log_artifact(run, str(file))
    store.set_terminated(run)
    return True
