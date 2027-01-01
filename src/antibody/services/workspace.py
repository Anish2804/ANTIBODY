"""Datasets and experiments of the general engine: storage, job planning and the job handler."""

from __future__ import annotations

import gzip
import json
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from psycopg.types.json import Json, Jsonb

from antibody.domain.access import Principal
from antibody.services.errors import Conflict, Invalid, NotFound
from antibody.services.jobs import Lease, cancel, enqueue
from antibody.services.ledger import audit, emit, new_id
from antibody.store.db import Database, Row, Tx, one
from antibody.workbench import datasets, gate
from antibody.workbench.datasets import Dataset, DatasetError
from antibody.workbench.experiment import (
    Edits,
    Experiment,
    Settings,
    Target,
    record_json,
)
from antibody.workbench.features import OnnxEncoder

Alive = Callable[..., None]
Kind = Literal["fit", "predict", "investigate", "doubtful", "compare"]
JOB = "lab"
MAX_DATASETS = 50
MAX_STORED_BYTES = 512 * 1024 * 1024
MAX_WAITING = 5
MAX_TARGETS = 25
KEPT_MODELS = 2
PLANTING_SEED = 1


def invalid(error: DatasetError) -> Invalid:
    return Invalid(error.code, str(error))


def _serialize(tx: Tx, who: Principal) -> None:
    """One change at a time per tenant: limits hold, and nothing is added to a deleted dataset."""
    tx.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"lab/{who.tenant_id}",))


def add_dataset(tx: Tx, who: Principal, dataset: Dataset) -> dict[str, Any]:
    """Store a validated dataset once. The same records again return the stored one."""
    who.require("lab.use")
    lines = "\n".join(json.dumps(record_json(r), ensure_ascii=False) for r in dataset.records)
    content = gzip.compress(lines.encode(), mtime=0)
    summary = dataset.summary()
    _serialize(tx, who)
    used = one(
        tx, "SELECT count(*) AS n, coalesce(sum(length(content)), 0) AS bytes, "
        "min(dataset_id) FILTER (WHERE fingerprint = %s) AS same "
        "FROM lab_datasets WHERE tenant_id = %s",
        summary["fingerprint"], who.tenant_id,
    )  # fmt: skip
    assert used is not None
    if used["same"] is not None:
        return {"dataset_id": used["same"], "summary": summary, "added": False}
    if used["n"] >= MAX_DATASETS or used["bytes"] + len(content) > MAX_STORED_BYTES:
        raise Conflict("WORKSPACE_FULL", "delete a dataset before adding another")
    dataset_id = new_id("ds")
    tx.execute(
        "INSERT INTO lab_datasets (tenant_id, dataset_id, name, fingerprint, summary, content, "
        "created_by) VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (who.tenant_id, dataset_id, dataset.name[:200], summary["fingerprint"], Jsonb(summary),
         content, who.principal_id),
    )  # fmt: skip
    audit(tx, who, "lab.dataset.add", dataset_id, fingerprint=summary["fingerprint"])
    return {"dataset_id": dataset_id, "summary": summary, "added": True}


def list_datasets(tx: Tx, who: Principal) -> list[Row]:
    who.require("lab.read")
    return tx.execute(
        "SELECT dataset_id, name, fingerprint, summary, created_at FROM lab_datasets "
        "WHERE tenant_id = %s ORDER BY created_at DESC",
        (who.tenant_id,),
    ).fetchall()


def load_dataset(tx: Tx, tenant: str, dataset_id: str) -> Dataset:
    row = one(
        tx, "SELECT name, summary, content FROM lab_datasets WHERE tenant_id = %s "
        "AND dataset_id = %s", tenant, dataset_id,
    )  # fmt: skip
    if row is None:
        raise NotFound("DATASET_NOT_FOUND")
    records = [json.loads(line) for line in gzip.decompress(row["content"]).decode().split("\n")]
    about = row["summary"]
    return datasets.from_records(
        row["name"], records, licence=about["licence"], source=about["source"]
    )


def delete_dataset(tx: Tx, who: Principal, dataset_id: str) -> None:
    """Remove the records and every experiment on them. Running jobs are stopped first."""
    who.require("lab.use")
    _serialize(tx, who)
    if one(tx, "SELECT 1 FROM lab_datasets WHERE tenant_id = %s AND dataset_id = %s",
           who.tenant_id, dataset_id) is None:  # fmt: skip
        raise NotFound("DATASET_NOT_FOUND")
    open_jobs = tx.execute(
        "SELECT j.job_id FROM jobs j JOIN lab_stages s USING (tenant_id, job_id) "
        "JOIN lab_experiments e USING (tenant_id, experiment_id) "
        "WHERE e.tenant_id = %s AND e.dataset_id = %s AND j.finished_at IS NULL "
        "AND j.status <> 'CANCELLED'",
        (who.tenant_id, dataset_id),
    ).fetchall()
    for job in open_jobs:
        cancel(tx, who.tenant_id, job["job_id"])
    tx.execute(
        "DELETE FROM lab_datasets WHERE tenant_id = %s AND dataset_id = %s",
        (who.tenant_id, dataset_id),
    )
    audit(tx, who, "lab.dataset.delete", dataset_id)


def create_experiment(
    tx: Tx, who: Principal, dataset_id: str, settings: dict[str, Any], planted: float
) -> dict[str, Any]:
    who.require("lab.use")
    _serialize(tx, who)
    if one(tx, "SELECT 1 FROM lab_datasets WHERE tenant_id = %s AND dataset_id = %s",
           who.tenant_id, dataset_id) is None:  # fmt: skip
        raise NotFound("DATASET_NOT_FOUND")
    experiment_id = new_id("lab")
    tx.execute(
        "INSERT INTO lab_experiments (tenant_id, experiment_id, dataset_id, settings, planted, "
        "created_by) VALUES (%s, %s, %s, %s, %s, %s)",
        (who.tenant_id, experiment_id, dataset_id, Jsonb(settings), planted, who.principal_id),
    )
    audit(tx, who, "lab.experiment.create", experiment_id, dataset=dataset_id)
    return {"experiment_id": experiment_id} | add_stage(tx, who, experiment_id, "fit", {})


def add_stage(
    tx: Tx, who: Principal, experiment_id: str, kind: Kind, request: dict[str, Any]
) -> dict[str, Any]:
    who.require("lab.use")
    _serialize(tx, who)
    if one(tx, "SELECT 1 FROM lab_experiments WHERE tenant_id = %s AND experiment_id = %s ", who.tenant_id, experiment_id) is None:  # fmt: skip
        raise NotFound("EXPERIMENT_NOT_FOUND")
    waiting = one(
        tx, "SELECT count(*) AS n FROM jobs WHERE tenant_id = %s AND kind = %s "
        "AND status IN ('QUEUED', 'FAILED_RETRYABLE')", who.tenant_id, JOB,
    )  # fmt: skip
    if waiting is not None and waiting["n"] >= MAX_WAITING:
        raise Conflict("TOO_MANY_WAITING", "wait for a running experiment or cancel one")
    stage_id = new_id("stage")
    job_id = enqueue(tx, who.tenant_id, JOB, {"experiment_id": experiment_id, "stage_id": stage_id})
    tx.execute(
        "INSERT INTO lab_stages (tenant_id, stage_id, experiment_id, kind, request, job_id) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (who.tenant_id, stage_id, experiment_id, kind, Jsonb(request), job_id),
    )
    return {"stage_id": stage_id, "job_id": job_id}


def list_experiments(tx: Tx, who: Principal) -> list[Row]:
    who.require("lab.read")
    return tx.execute(
        "SELECT e.experiment_id, e.settings, e.planted, e.created_at, d.name AS dataset, "
        "(SELECT s.result -> 0 -> 'verdict' ->> 'outcome' FROM lab_stages s "
        " WHERE (s.tenant_id, s.experiment_id) = (e.tenant_id, e.experiment_id) "
        " AND s.kind = 'compare' AND s.result IS NOT NULL ORDER BY s.created_at DESC LIMIT 1) "
        "AS outcome FROM lab_experiments e JOIN lab_datasets d USING (tenant_id, dataset_id) "
        "WHERE e.tenant_id = %s ORDER BY e.created_at DESC LIMIT 100",
        (who.tenant_id,),
    ).fetchall()


def get_stage(tx: Tx, who: Principal, stage_id: str) -> Row:
    who.require("lab.read")
    row = one(
        tx, "SELECT s.stage_id, s.experiment_id, s.kind, s.result, s.model IS NOT NULL AS model, "
        "j.job_id, j.status, j.progress, j.error, j.attempts FROM lab_stages s "
        "JOIN jobs j USING (tenant_id, job_id) WHERE s.tenant_id = %s AND s.stage_id = %s",
        who.tenant_id, stage_id,
    )  # fmt: skip
    if row is None:
        raise NotFound("STAGE_NOT_FOUND")
    return row


def get_model(tx: Tx, who: Principal, stage_id: str) -> bytes:
    who.require("lab.read")
    row = one(tx, "SELECT model FROM lab_stages WHERE tenant_id = %s AND stage_id = %s",
              who.tenant_id, stage_id)  # fmt: skip
    if row is None or row["model"] is None:
        raise NotFound("MODEL_NOT_FOUND")
    return gzip.decompress(row["model"])


def report(tx: Tx, who: Principal, experiment_id: str, include_data: bool) -> dict[str, Any]:
    """The same format as the browser and the command write, so either can replay it."""
    who.require("lab.read")
    row = one(
        tx, "SELECT dataset_id, settings, planted FROM lab_experiments "
        "WHERE tenant_id = %s AND experiment_id = %s", who.tenant_id, experiment_id,
    )  # fmt: skip
    if row is None:
        raise NotFound("EXPERIMENT_NOT_FOUND")
    stages = tx.execute(
        "SELECT kind, result FROM lab_stages WHERE tenant_id = %s AND experiment_id = %s "
        "AND result IS NOT NULL ORDER BY created_at, stage_id",
        (who.tenant_id, experiment_id),
    ).fetchall()
    done = {kind: [s["result"] for s in stages if s["kind"] == kind]
            for kind in ("fit", "investigate", "doubtful", "compare")}  # fmt: skip
    if not done["fit"]:
        raise Conflict("NOT_FINISHED", "the model has not been trained yet")
    first = done["fit"][0]
    found: dict[str, Any] = {
        **first["report"], "investigations": done["investigate"],
        "candidates": [c for results in done["compare"] for c in results],
    }  # fmt: skip
    if done["doubtful"]:
        found["doubtful"] = done["doubtful"][-1]
    if include_data:
        dataset, _ = _prepare(load_dataset(tx, who.tenant_id, row["dataset_id"]), row["planted"])
        found["records"] = [record_json(r) for r in dataset.records]
    return found


def records(
    tx: Tx, who: Principal, dataset_id: str, planted: float, query: str, label: str | None
) -> list[dict[str, str]]:
    who.require("lab.read")
    dataset, _ = _prepare(load_dataset(tx, who.tenant_id, dataset_id), planted)
    needle = query.strip().lower()
    return [
        record_json(r) for r in dataset.records
        if (label is None or r.label == label) and (needle in r.text.lower() or needle == r.record_id)
    ]  # fmt: skip


def _prepare(dataset: Dataset, planted: float) -> tuple[Dataset, list[str]]:
    if planted:
        return datasets.plant_errors(dataset, planted, PLANTING_SEED)
    return dataset, []


class Workspace:
    """Runs stages in the worker. Recent models stay in memory; older ones are fitted again."""

    def __init__(self, db: Database, encoder: Path | None, threads: int) -> None:
        self._db = db
        self._encoder_path = encoder
        self._threads = threads
        self._encoder: OnnxEncoder | None = None
        self._recent: OrderedDict[tuple[str, str], tuple[Experiment, list[str]]] = OrderedDict()

    def _featurizer(self, settings: Settings) -> OnnxEncoder | None:
        if settings.features == "words":
            return None
        if self._encoder is None:
            path = self._encoder_path
            if path is None or not path.is_file():
                raise Invalid("ENCODER_NOT_CONFIGURED", "run scripts/lab_assets.py or set ANTIBODY_LAB_ENCODER")  # fmt: skip
            self._encoder = OnnxEncoder(path, path.with_name("tokenizer.json"), self._threads)
        return self._encoder

    def _open(
        self, tenant: str, experiment_id: str, progress: Callable[[str, int, int], None]
    ) -> tuple[Experiment, list[str]]:
        key = (tenant, experiment_id)
        if (known := self._recent.get(key)) is not None:
            self._recent.move_to_end(key)
            known[0].on_progress(progress)
            return known
        with self._db.tx() as tx:
            row = one(
                tx, "SELECT dataset_id, settings, planted FROM lab_experiments "
                "WHERE tenant_id = %s AND experiment_id = %s", tenant, experiment_id,
            )  # fmt: skip
            if row is None:
                raise NotFound("EXPERIMENT_NOT_FOUND")
            stored = load_dataset(tx, tenant, row["dataset_id"])
        dataset, planted = _prepare(stored, row["planted"])
        settings = Settings(**row["settings"])
        run = Experiment(dataset, settings, self._featurizer(settings), progress)
        run.fit()
        self._recent[key] = (run, planted)
        while len(self._recent) > KEPT_MODELS:
            self._recent.popitem(last=False)
        return run, planted

    def handle(self, job: Lease, alive: Alive) -> tuple[dict[str, Any], Callable[[Tx], None]]:
        tenant, stage_id = job.tenant_id, job.payload["stage_id"]
        with self._db.tx() as tx:
            stage = one(
                tx, "SELECT experiment_id, kind, request FROM lab_stages WHERE tenant_id = %s "
                "AND stage_id = %s", tenant, stage_id,
            )  # fmt: skip
        if stage is None:
            raise NotFound("STAGE_NOT_FOUND", "the experiment was deleted")

        def progress(name: str, done: int, total: int) -> None:
            alive(done=done, total=total, unit="steps", stage=name)

        try:
            run, planted = self._open(tenant, stage["experiment_id"], progress)
            result, model = self._compute(run, planted, stage["kind"], stage["request"])
        except DatasetError as error:
            raise invalid(error) from None

        def commit(tx: Tx) -> None:
            tx.execute(
                "UPDATE lab_stages SET result = %s, model = %s "
                "WHERE tenant_id = %s AND stage_id = %s",
                (Json(result), model, tenant, stage_id),
            )
            emit(tx, tenant, "experiment", stage["experiment_id"], f"lab.{stage['kind']}")

        return {"stage_id": stage_id}, commit

    @staticmethod
    def _compute(
        run: Experiment, planted: list[str], kind: Kind, request: dict[str, Any]
    ) -> tuple[Any, bytes | None]:
        targets = [Target(**t) for t in request.get("targets", ())]
        if kind == "fit":
            summary = run.to_report()
            for key in ("investigations", "candidates", "doubtful"):
                summary.pop(key, None)
            if planted:
                summary["planted_errors"] = planted
            by_id = {r.record_id: record_json(r) for r in run.dataset.records}
            conflicts = [[by_id[i] for i in g] for g in summary["dataset"]["conflicts"]]
            return {"report": summary, "labels": run.labels, "planted": planted,
                    "conflicts": conflicts}, None  # fmt: skip
        if kind == "predict":
            return run.predict(request["texts"]), None
        if kind == "investigate":
            found = run.investigate(
                targets, request["methods"], request["shown"], request["verify"]
            )
            return found, None
        if kind == "doubtful":
            return run.doubtful(request["shown"]), None
        edits, limits = Edits.from_json(request["edits"]), gate.Limits(**request["limits"])
        judged = run.compare(edits, targets, limits)
        weights = run.repair("reviewed", edits).weights
        model = json.dumps(run.describe_model(weights), ensure_ascii=False)
        return judged, gzip.compress(model.encode(), mtime=0)
