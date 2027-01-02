"""Datasets and experiments of the general engine: storage, job planning and the job handler."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import tempfile
import zipfile
from collections import OrderedDict
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray
from psycopg.types.json import Json, Jsonb

from antibody.domain.access import Principal
from antibody.services.errors import Conflict, Invalid, NotFound
from antibody.services.jobs import Lease, cancel, enqueue
from antibody.services.ledger import audit, emit, new_id
from antibody.store.db import Database, Row, Tx, one
from antibody.workbench import datasets, gate, models
from antibody.workbench.datasets import Dataset, DatasetError
from antibody.workbench.experiment import (
    Edits,
    Experiment,
    Settings,
    Target,
    record_json,
)
from antibody.workbench.features import OnnxEncoder
from antibody.workbench.investigation import Investigation

Alive = Callable[..., None]
Kind = Literal["fit", "predict", "investigate", "doubtful", "compare"]
JOB = "lab"
MAX_DATASETS = 50
MAX_STORED_BYTES = 512 * 1024 * 1024
MAX_WAITING = 5
MAX_TARGETS = 25
MAX_MODELS = 100
KEPT_MODELS = 2
PLANTING_SEED = 1
ZIP = b"PK"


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


def _room(tx: Tx, who: Principal) -> None:
    waiting = one(
        tx, "SELECT count(*) AS n FROM jobs WHERE tenant_id = %s AND kind = %s "
        "AND status IN ('QUEUED', 'FAILED_RETRYABLE')", who.tenant_id, JOB,
    )  # fmt: skip
    if waiting is not None and waiting["n"] >= MAX_WAITING:
        raise Conflict("TOO_MANY_WAITING", "wait for a running experiment or cancel one")


def add_stage(
    tx: Tx, who: Principal, experiment_id: str, kind: Kind, request: dict[str, Any]
) -> dict[str, Any]:
    who.require("lab.use")
    _serialize(tx, who)
    if one(tx, "SELECT 1 FROM lab_experiments WHERE tenant_id = %s AND experiment_id = %s ", who.tenant_id, experiment_id) is None:  # fmt: skip
        raise NotFound("EXPERIMENT_NOT_FOUND")
    _room(tx, who)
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


def add_model(
    tx: Tx, who: Principal, name: str, given: Any, dataset_id: str | None, origin: str
) -> dict[str, Any]:
    """Store a validated model as the next version of ``name``. Equal content keeps its version."""
    who.require("lab.use")
    try:
        described, weights = models.check(given)
    except DatasetError as error:
        raise invalid(error) from None
    digest = models.fingerprint(described, weights)
    content = json.dumps(given, ensure_ascii=False).encode()
    return _store(tx, who, name, digest, described, content, dataset_id, origin)


def _store(
    tx: Tx, who: Principal, name: str, digest: str, described: dict[str, Any], plain: bytes,
    dataset_id: str | None, origin: str,
) -> dict[str, Any]:  # fmt: skip
    _serialize(tx, who)
    used = one(
        tx, "SELECT count(*) AS n, coalesce(sum(length(content)), 0) AS bytes, "
        "coalesce(max(version) FILTER (WHERE name = %s), 0) AS latest FROM lab_models "
        "WHERE tenant_id = %s", name, who.tenant_id,
    )  # fmt: skip
    same = one(
        tx, "SELECT model_id, version FROM lab_models WHERE tenant_id = %s AND name = %s "
        "AND fingerprint = %s", who.tenant_id, name, digest,
    )  # fmt: skip
    if same is not None:
        return {**same, "fingerprint": digest, "added": False}
    content = gzip.compress(plain, mtime=0)
    assert used is not None
    if used["n"] >= MAX_MODELS or used["bytes"] + len(content) > MAX_STORED_BYTES:
        raise Conflict("WORKSPACE_FULL", "delete a model before adding another")
    summary = {"labels": described["labels"], "features": described["features"],
               "settings": described.get("settings"), "origin": origin}  # fmt: skip
    model_id, version = new_id("model"), used["latest"] + 1
    tx.execute(
        "INSERT INTO lab_models (tenant_id, model_id, name, version, fingerprint, summary, content, "
        "dataset_id, created_by) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (who.tenant_id, model_id, name, version, digest, Jsonb(summary), content, dataset_id,
         who.principal_id),
    )  # fmt: skip
    audit(tx, who, "lab.model.add", model_id, fingerprint=digest, origin=origin)
    return {"model_id": model_id, "version": version, "fingerprint": digest, "added": True}


def keep_candidate(tx: Tx, who: Principal, name: str, stage_id: str) -> dict[str, Any]:
    """Name the reviewed candidate of a comparison. Only an accepted one may become a version."""
    who.require("lab.use")
    row = one(
        tx, "SELECT s.result -> 0 -> 'verdict' ->> 'outcome' AS outcome, e.dataset_id "
        "FROM lab_stages s JOIN lab_experiments e USING (tenant_id, experiment_id) "
        "WHERE s.tenant_id = %s AND s.stage_id = %s AND s.model IS NOT NULL",
        who.tenant_id, stage_id,
    )  # fmt: skip
    if row is None:
        raise NotFound("MODEL_NOT_FOUND")
    if row["outcome"] != "ELIGIBLE":
        raise Conflict("NOT_ACCEPTED", "only an accepted repair can become a version")
    content = get_model(tx, who, stage_id)
    origin = f"stage {stage_id}"
    if not content.startswith(ZIP):
        return add_model(tx, who, name, json.loads(content), row["dataset_id"], origin)
    # Only the worker's own adapters arrive here. Nobody can import one, because reading it runs more code.
    about, digest = _adapter_facts(content)
    described = {**about, "features": {"kind": "language", "sha256": about["base"]["sha256"]}}
    return _store(tx, who, name, digest, described, content, row["dataset_id"], origin)


def _adapter_facts(packed: bytes) -> tuple[dict[str, Any], str]:
    with zipfile.ZipFile(io.BytesIO(packed)) as archive:
        weights = archive.read("adapter_model.safetensors")
        return json.loads(archive.read("antibody.json")), hashlib.sha256(weights).hexdigest()


def list_models(tx: Tx, who: Principal) -> list[Row]:
    who.require("lab.read")
    return tx.execute(
        "SELECT model_id, name, version, fingerprint, summary, dataset_id, created_at "
        "FROM lab_models WHERE tenant_id = %s ORDER BY name, version DESC", (who.tenant_id,),
    ).fetchall()  # fmt: skip


def _model(tx: Tx, tenant: str, model_id: str) -> bytes:
    row = one(tx, "SELECT content FROM lab_models WHERE tenant_id = %s AND model_id = %s",
              tenant, model_id)  # fmt: skip
    if row is None:
        raise NotFound("MODEL_NOT_FOUND")
    return gzip.decompress(row["content"])


def export_model(tx: Tx, who: Principal, model_id: str) -> bytes:
    who.require("lab.read")
    return _model(tx, who.tenant_id, model_id)


def delete_model(tx: Tx, who: Principal, model_id: str) -> None:
    who.require("lab.use")
    removed = tx.execute("DELETE FROM lab_models WHERE tenant_id = %s AND model_id = %s",
                         (who.tenant_id, model_id)).rowcount  # fmt: skip
    if not removed:
        raise NotFound("MODEL_NOT_FOUND")
    audit(tx, who, "lab.model.delete", model_id)


def compare_models(tx: Tx, who: Principal, request: dict[str, Any]) -> dict[str, Any]:
    """Plan a comparison of two stored models. The verdict becomes the result of the job."""
    who.require("lab.use")
    _serialize(tx, who)
    found = tx.execute(
        "SELECT model_id FROM lab_models WHERE tenant_id = %s AND model_id = ANY(%s)",
        (who.tenant_id, [request["first"], request["second"]]),
    ).fetchall()
    if {row["model_id"] for row in found} != {request["first"], request["second"]}:
        raise NotFound("MODEL_NOT_FOUND")
    if one(tx, "SELECT 1 FROM lab_datasets WHERE tenant_id = %s AND dataset_id = %s",
           who.tenant_id, request["dataset_id"]) is None:  # fmt: skip
        raise NotFound("DATASET_NOT_FOUND")
    _room(tx, who)
    return {"job_id": enqueue(tx, who.tenant_id, JOB, {"comparison": request})}


def _prepare(dataset: Dataset, planted: float) -> tuple[Dataset, list[str]]:
    if planted:
        return datasets.plant_errors(dataset, planted, PLANTING_SEED)
    return dataset, []


class Workspace:
    """Runs stages in the worker. Recent models stay in memory; older ones are fitted again."""

    def __init__(
        self, db: Database, encoder: Path | None, threads: int, language_model: Path | None = None
    ) -> None:
        self._db = db
        self._encoder_path = encoder
        self._threads = threads
        self._encoder: OnnxEncoder | None = None
        self._language_model = language_model
        self._recent: OrderedDict[tuple[str, str], tuple[Investigation[Any], list[str]]]
        self._recent = OrderedDict()
        # Checkpoints of the resident language model. They hold what it learned from the data, so
        # they live no longer than the model in memory.
        self._checkpoints: tempfile.TemporaryDirectory[str] | None = None

    def _featurizer(self, kind: str) -> OnnxEncoder | None:
        if kind == "words":
            return None
        if self._encoder is None:
            path = self._encoder_path
            if path is None or not path.is_file():
                raise Invalid("ENCODER_NOT_CONFIGURED", "run scripts/lab_assets.py or set ANTIBODY_LAB_ENCODER")  # fmt: skip
            self._encoder = OnnxEncoder(path, path.with_name("tokenizer.json"), self._threads)
        return self._encoder

    def _open(
        self, tenant: str, experiment_id: str, progress: Callable[[str, int, int], None]
    ) -> tuple[Investigation[Any], list[str]]:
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
        run = self._build(dataset, row["settings"], progress)
        run.fit()
        self._recent[key] = (run, planted)
        while len(self._recent) > KEPT_MODELS:
            self._recent.popitem(last=False)
        return run, planted

    def _build(
        self, dataset: Dataset, given: dict[str, Any], progress: Callable[[str, int, int], None]
    ) -> Investigation[Any]:
        if self._checkpoints is not None:  # a language model is resident and leaves first
            self._recent.clear()
            self._checkpoints.cleanup()
            self._checkpoints = None
        if given["features"] != "language":
            settings = Settings(given["features"], given["l2"])
            return Experiment(dataset, settings, self._featurizer(settings.features), progress)
        # Imported here: the API process plans these experiments without loading torch.
        from antibody.workbench.language import LanguageExperiment, LanguageSettings

        base = self._base()
        self._checkpoints = tempfile.TemporaryDirectory(prefix="antibody-lab-")
        return LanguageExperiment(
            dataset, base, Path(self._checkpoints.name),
            LanguageSettings(**given["language"]), progress=progress,
        )  # fmt: skip

    def handle(self, job: Lease, alive: Alive) -> tuple[dict[str, Any], Callable[[Tx], None]]:
        if "comparison" in job.payload:
            return self._compare(job.tenant_id, job.payload["comparison"]), lambda _tx: None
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

    def _compare(self, tenant: str, request: dict[str, Any]) -> dict[str, Any]:
        with self._db.tx() as tx:
            given = [_model(tx, tenant, request[side]) for side in ("first", "second")]
            dataset = load_dataset(tx, tenant, request["dataset_id"])
        try:
            pair = [self._stored(content) for content in given]
            return models.compare(pair[0], pair[1], dataset, gate.Limits(**request["limits"]))
        except DatasetError as error:
            raise invalid(error) from None

    def _stored(self, content: bytes) -> models.Model:
        if content.startswith(ZIP):
            return StoredAdapter(content, self._base())
        described, weights = models.check(json.loads(content))
        encoder = self._featurizer(described["features"]["kind"])
        return models.Classifier(described, weights, encoder)

    def _base(self) -> Path:
        """The base model's folder, after the resident models made room for it."""
        if self._language_model is None or not self._language_model.is_dir():
            raise Invalid("LANGUAGE_MODEL_NOT_CONFIGURED", "set ANTIBODY_BASE_MODEL")
        self._recent.clear()
        return self._language_model

    @staticmethod
    def _compute(
        run: Investigation[Any], planted: list[str], kind: Kind, request: dict[str, Any]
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
            shown, verify = request["shown"], request["verify"]
            if isinstance(run, Experiment):
                return run.investigate(targets, request["methods"], shown, verify), None
            return run.investigate(targets, shown=shown, verify=verify), None
        if kind == "doubtful":
            return run.doubtful(request["shown"]), None
        edits, limits = Edits.from_json(request["edits"]), gate.Limits(**request["limits"])
        judged = run.compare(edits, targets, limits, other_uses=isinstance(run, Experiment))
        candidate = run.repair("reviewed", edits).model
        if isinstance(run, Experiment):
            content = json.dumps(run.describe_model(candidate), ensure_ascii=False).encode()
        else:
            content = _zipped(run, candidate)
        return judged, gzip.compress(content, mtime=0)


class StoredAdapter:
    """A kept adapter of a language model. The model is in memory only while it answers, so two can be compared."""

    def __init__(self, packed: bytes, base: Path) -> None:
        self._packed, self._base = packed, base
        about, self.fingerprint = _adapter_facts(packed)
        self.labels: list[str] = about["labels"]

    def probabilities(self, texts: Sequence[str]) -> NDArray[np.float64]:
        from antibody.workbench.language import SavedAdapter

        with tempfile.TemporaryDirectory(prefix="antibody-lab-") as folder:
            with zipfile.ZipFile(io.BytesIO(self._packed)) as archive:
                archive.extractall(folder)
            return SavedAdapter(Path(folder), self._base).probabilities(texts)


def _zipped(run: Investigation[Any], candidate: Any) -> bytes:
    """An adapter is several files. They are packed without dates, so equal models stay equal."""
    packed = io.BytesIO()
    with tempfile.TemporaryDirectory() as directory, zipfile.ZipFile(packed, "w") as archive:
        for file in sorted(run.save(Path(directory) / "adapter", candidate).iterdir()):
            archive.writestr(zipfile.ZipInfo(file.name), file.read_bytes())
    return packed.getvalue()
