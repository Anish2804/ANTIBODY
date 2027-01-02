"""HTTP surface of the general engine: datasets, experiments and their stages."""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from antibody.api import schemas as body
from antibody.api.dependencies import Caller, Db, Key, Svc, Who, command
from antibody.domain.access import Principal
from antibody.services import workspace
from antibody.services.errors import Invalid
from antibody.workbench import datasets, hub
from antibody.workbench.datasets import DatasetError

UPLOAD = "/v1/lab/datasets"
PREVIEW = "/v1/lab/preview"
MODEL_IMPORT = "/v1/lab/models/import"
router = APIRouter()
Format = Literal["csv", "tsv", "json", "jsonl", "parquet"]
Described = Annotated[str, Query(max_length=300)]
Column = Annotated[str | None, Query(max_length=200)]


def _store(service: Any, who: Principal, build: Any) -> dict[str, Any]:
    """Parse outside any transaction: a slow file must not hold a database connection."""
    dataset = _parsed(build)
    with service.db.tx() as tx:
        return workspace.add_dataset(tx, who, dataset)


def _parsed(read: Any) -> Any:
    try:
        return read()
    except DatasetError as error:
        raise workspace.invalid(error) from None


@router.post(PREVIEW)
async def preview(request: Request, who: Caller, service: Svc, format: Format) -> JSONResponse:
    """Columns and first rows of a file. Nothing is stored."""
    who.require("lab.use")
    async with service.uploads:
        data = await request.body()

        def read() -> dict[str, Any]:
            return datasets.table(datasets.read_rows(data, format))

        return JSONResponse(jsonable_encoder(await run_in_threadpool(_parsed, read)))


@router.post(UPLOAD, status_code=201)
async def upload(
    request: Request, who: Caller, service: Svc, name: Annotated[str, Query(max_length=200)],
    format: Format, text: Column = None, label: Column = None, split: Column = None,
    licence: Described = "not stated", source: Described = "uploaded",
) -> dict[str, Any]:  # fmt: skip
    """The file is the request body. Equal content is stored once, so a retry is harmless."""
    who.require("lab.use")
    async with service.uploads:
        data = await request.body()

        def build() -> datasets.Dataset:
            rows = datasets.read_rows(data, format)
            return datasets.build(name, rows, text=text, label=label, split=split,
                                  licence=licence, source=source)  # fmt: skip

        return await run_in_threadpool(_store, service, who, build)


@router.post("/v1/lab/import/preview")
def preview_import(request: body.ImportDataset, who: Caller) -> JSONResponse:
    who.require("lab.use")
    found = _parsed(lambda: datasets.table(hub.dataset_rows(request.name, request.config)))
    return JSONResponse(jsonable_encoder(found))


@router.post("/v1/lab/import", status_code=201)
def import_dataset(request: body.ImportDataset, who: Caller, service: Svc) -> dict[str, Any]:
    who.require("lab.use")

    def build() -> datasets.Dataset:
        rows = hub.dataset_rows(request.name, request.config)
        return datasets.build(
            request.name, rows, text=request.text, label=request.label, split=request.split,
            source=f"https://huggingface.co/datasets/{request.name}",
        )  # fmt: skip

    return _store(service, who, build)


@router.get("/v1/lab/datasets")
def list_datasets(who: Who, tx: Db) -> Any:
    who.require("lab.read")
    return jsonable_encoder({"items": workspace.list_datasets(tx, who)})


@router.get("/v1/lab/datasets/{dataset_id}/records")
def records(
    dataset_id: str, who: Who, tx: Db, query: Annotated[str, Query(max_length=200)] = "",
    label: Annotated[str | None, Query(max_length=100)] = None,
    planted: Annotated[float, Query(ge=0, le=0.4)] = 0,
    offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:  # fmt: skip
    who.require("lab.read")
    found = workspace.records(tx, who, dataset_id, planted, query, label)
    return {"total": len(found), "items": found[offset : offset + limit]}


@router.delete("/v1/lab/datasets/{dataset_id}", status_code=204)
def delete_dataset(dataset_id: str, who: Who, tx: Db) -> None:
    who.require("lab.use")
    workspace.delete_dataset(tx, who, dataset_id)


@router.get("/v1/lab/experiments")
def list_experiments(who: Who, tx: Db) -> Any:
    who.require("lab.read")
    return jsonable_encoder({"items": workspace.list_experiments(tx, who)})


@router.post("/v1/lab/experiments", status_code=202)
def create_experiment(request: body.CreateExperiment, who: Who, key: Key, tx: Db) -> JSONResponse:
    given = request.model_dump(mode="json")
    return command(
        tx, who, "lab.use", key, given,
        lambda: workspace.create_experiment(tx, who, **given), 202,
    )  # fmt: skip


@router.post("/v1/lab/experiments/{experiment_id}/stages", status_code=202)
def create_stage(
    experiment_id: str, request: body.Stage, who: Who, key: Key, tx: Db
) -> JSONResponse:
    given = request.model_dump(mode="json")
    kind = given.pop("kind")
    return command(
        tx, who, "lab.use", key, {"experiment": experiment_id, "kind": kind, **given},
        lambda: workspace.add_stage(tx, who, experiment_id, kind, given), 202,
    )  # fmt: skip


@router.get("/v1/lab/experiments/{experiment_id}/report")
def report(experiment_id: str, who: Who, tx: Db, include_data: bool = False) -> dict[str, Any]:
    who.require("lab.read")
    return workspace.report(tx, who, experiment_id, include_data)


@router.get("/v1/lab/stages/{stage_id}")
def stage(stage_id: str, who: Who, tx: Db) -> Any:
    who.require("lab.read")
    return jsonable_encoder(workspace.get_stage(tx, who, stage_id))


@router.get("/v1/lab/stages/{stage_id}/model")
def model(stage_id: str, who: Who, tx: Db) -> Response:
    who.require("lab.read")
    return model_file(workspace.get_model(tx, who, stage_id))


def model_file(content: bytes) -> Response:
    kind = "application/zip" if content.startswith(workspace.ZIP) else "application/json"
    return Response(content, media_type=kind)


@router.get("/v1/lab/models")
def list_models(who: Who, tx: Db) -> Any:
    who.require("lab.read")
    return jsonable_encoder({"items": workspace.list_models(tx, who)})


@router.post("/v1/lab/models", status_code=201)
def keep_model(request: body.KeepModel, who: Who, tx: Db) -> dict[str, Any]:
    """Make the accepted candidate of a comparison the next version of a name."""
    who.require("lab.use")
    return workspace.keep_candidate(tx, who, request.name, request.stage_id)


@router.post(MODEL_IMPORT, status_code=201)
async def import_model(
    request: Request,
    who: Caller,
    service: Svc,
    name: Annotated[str, Query(pattern=body.MODEL_NAME)],
) -> dict[str, Any]:
    """The body is a model exported here, by the command or by the browser."""
    who.require("lab.use")
    async with service.uploads:
        data = await request.body()

        def store() -> dict[str, Any]:
            try:
                given = json.loads(data)
            except (ValueError, RecursionError):
                raise Invalid("UNKNOWN_MODEL", "the file is not JSON") from None
            with service.db.tx() as tx:
                return workspace.add_model(tx, who, name, given, None, "import")

        return await run_in_threadpool(store)


@router.post("/v1/lab/models/compare", status_code=202)
def compare_models(request: body.CompareModels, who: Who, key: Key, tx: Db) -> JSONResponse:
    given = request.model_dump(mode="json")
    return command(
        tx, who, "lab.use", key, given, lambda: workspace.compare_models(tx, who, given), 202
    )


@router.get("/v1/lab/models/{model_id}")
def export_model(model_id: str, who: Who, tx: Db) -> Response:
    who.require("lab.read")
    return model_file(workspace.export_model(tx, who, model_id))


@router.delete("/v1/lab/models/{model_id}", status_code=204)
def delete_model(model_id: str, who: Who, tx: Db) -> None:
    who.require("lab.use")
    workspace.delete_model(tx, who, model_id)
