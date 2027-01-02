"""HTTP surface. Handlers translate between HTTP and the service layer and hold no rules."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import secrets
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from contextvars import copy_context
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any

import psycopg
from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from opentelemetry.trace import SpanKind
from psycopg_pool import PoolTimeout
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from antibody import tracing
from antibody.api import lab, metrics
from antibody.api import schemas as body
from antibody.api.dependencies import Caller, Db, Key, Service, Svc, Who, command
from antibody.assistant.pipeline import Document, Trace
from antibody.domain.access import Forbidden, Principal
from antibody.domain.manifest import Bundle
from antibody.services import (
    auth,
    cases,
    conduct,
    errors,
    intake,
    investigation,
    jobs,
    monitoring,
    patches,
    releases,
    resolution,
    telemetry,
    views,
)
from antibody.services.ledger import TRACE, audit, idempotent
from antibody.store.db import Database, one
from antibody.workbench.datasets import MAX_BYTES

log = logging.getLogger("antibody.api")

MAX_BODY_BYTES = 256 * 1024
SSE_POLL_SECONDS = 0.5
SSE_HEARTBEAT_SECONDS = 15.0
SSE_BATCH = 200
# A reader further behind than this reloads its lists instead of receiving every old event.
SSE_MAX_BACKLOG = 1000
SSE_LIMIT_PER_TENANT = 10

STATUS = {
    auth.Unauthenticated: 401, errors.NotFound: 404, errors.Conflict: 409, errors.Stale: 412,
    errors.Invalid: 422, errors.Unavailable: 503, errors.Throttled: 429, auth.TooManyAttempts: 429,
}  # fmt: skip


def _problem(status: int, code: str, request: Request, **extra: Any) -> JSONResponse:
    trace_id = getattr(request.state, "trace_id", None)
    content = {
        "code": code, "trace_id": trace_id, "retryable": status in (429, 503, 504), **extra,
    }  # fmt: skip
    return JSONResponse(content, status)


class Envelope:
    """Size limit, trace, timing and security headers around every request.

    Written against ASGI because the framework's function middleware starts a task and a stream for
    each request, which took a tenth of the processor time of a short read.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        request = Request(scope)
        # A caller's own trace header is ignored: it could tie requests of several users together.
        with tracing.span(request.method, SpanKind.SERVER) as current:
            trace = request.state.trace_id = tracing.identifier() or secrets.token_hex(8)
            TRACE.set(trace)
            started = time.perf_counter()

            async def finish(message: Message) -> None:
                if message["type"] == "http.response.start":
                    status = message["status"]
                    route = getattr(scope.get("route"), "path", "unmatched")
                    seconds = time.perf_counter() - started
                    metrics.LATENCY.labels(request.method, route, status).observe(seconds)
                    # The route template, not the URL: identifiers and query strings stay out of the log.
                    log.info("trace=%s %s %s %d %.0f ms", trace, request.method, route, status,
                             seconds * 1000)  # fmt: skip
                    current.update_name(f"{request.method} {route}")
                    current.set_attribute("http.response.status_code", status)
                    headers = MutableHeaders(scope=message)
                    headers["X-Trace-Id"] = trace
                    headers["X-Content-Type-Options"] = "nosniff"
                    headers.setdefault(
                        "Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"
                    )
                    headers.setdefault("Cache-Control", "no-store")
                await send(message)

            if self._too_large(request):
                await _problem(413, "BODY_TOO_LARGE", request)(scope, receive, finish)
            else:
                await self._app(scope, receive, finish)

    @staticmethod
    def _too_large(request: Request) -> bool:
        length = request.headers.get("content-length", "0")
        large = request.url.path in (lab.UPLOAD, lab.PREVIEW, lab.MODEL_IMPORT)
        return request.method == "POST" and (
            not length.isdigit() or int(length) > (MAX_BYTES if large else MAX_BODY_BYTES)
            or "transfer-encoding" in request.headers
        )  # fmt: skip


def create_app(service_factory: Callable[[], Service], *, secure_cookies: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.service = await asyncio.to_thread(service_factory)
        yield
        app.state.service.executor.shutdown(cancel_futures=True)
        app.state.service.db.close()

    app = FastAPI(
        title="ANTIBODY", version="1", lifespan=lifespan, docs_url=None, redoc_url=None,
        # The framework's own spans hold full paths, and its error records hold rejected input.
        telemetry={"tracing": False, "metrics": False, "logs": False},
    )  # fmt: skip

    app.add_middleware(Envelope)

    @app.exception_handler(errors.ServiceError)
    async def service_error(request: Request, error: errors.ServiceError) -> JSONResponse:
        return _problem(STATUS[type(error)], error.code, request, detail=str(error))

    @app.exception_handler(Forbidden)
    async def forbidden(request: Request, error: Forbidden) -> JSONResponse:
        return _problem(403, "FORBIDDEN", request, detail=str(error))

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException) -> JSONResponse:
        response = _problem(error.status_code, str(error.detail).upper().replace(" ", "_"), request)
        response.headers.update(error.headers or {})
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, error: RequestValidationError) -> JSONResponse:
        found = error.errors()
        malformed = any(e["type"] == "json_invalid" for e in found)
        # Field paths and rule names only: echoing input could reflect secrets.
        fields = [{"path": ".".join(map(str, e["loc"])), "rule": e["type"]} for e in found]
        status, code = (400, "MALFORMED_JSON") if malformed else (422, "INVALID_FIELDS")
        return _problem(status, code, request, fields=fields)

    @app.exception_handler(PoolTimeout)
    @app.exception_handler(psycopg.OperationalError)
    async def database_down(request: Request, error: Exception) -> JSONResponse:
        log.error("trace=%s database unavailable: %s", request.state.trace_id,
                  type(error).__name__)  # fmt: skip
        return _problem(503, "DATABASE_UNAVAILABLE", request)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, error: Exception) -> JSONResponse:
        log.error("trace=%s unhandled error", request.state.trace_id, exc_info=error)
        return _problem(500, "INTERNAL", request)

    _add_routes(app, secure_cookies)
    app.include_router(lab.router)
    return app


def _generation(value: Annotated[str, Header(alias="If-Match")]) -> int:
    text = value.strip('"')
    if not text.isdigit():
        raise errors.Invalid("IF_MATCH_NOT_A_GENERATION")
    return int(text)


Generation = Annotated[int, Depends(_generation)]


def _encode_cursor(created_at: Any, incident_id: str) -> str:
    return base64.urlsafe_b64encode(f"{created_at.isoformat()}|{incident_id}".encode()).decode()


def _decode_cursor(cursor: str) -> tuple[str, str]:
    try:
        at, incident_id = base64.urlsafe_b64decode(cursor).decode().split("|")
        from datetime import datetime

        datetime.fromisoformat(at)
    except (ValueError, binascii.Error):
        raise errors.Invalid("BAD_CURSOR") from None
    return at, incident_id


def _add_routes(app: FastAPI, secure_cookies: bool) -> None:
    @app.get("/livez")
    async def livez() -> dict[str, str]:
        return {"status": "alive"}

    @app.get("/readyz")
    def readyz(tx: Db) -> dict[str, str]:
        tx.execute("SELECT 1 FROM deployments LIMIT 1")
        return {"status": "ready"}

    @app.get("/metrics")
    def scrape(who: Who) -> Response:
        who.require("audit.read")
        return metrics.render()

    @app.post("/v1/session", status_code=201)
    def login(
        request: body.Login, http: Request, response: Response, service: Svc
    ) -> dict[str, str]:
        try:
            with service.db.tx() as tx:
                token, csrf = auth.login(tx, request.tenant, request.login, request.password,
                                         http.cookies.get("antibody_session"))  # fmt: skip
        except auth.Unauthenticated:
            with service.db.tx() as tx:
                auth.record_failure(tx, request.tenant, request.login)
            raise
        response.set_cookie(
            "antibody_session", token, max_age=auth.SESSION_HOURS * 3600, httponly=True,
            secure=secure_cookies, samesite="strict", path="/",
        )  # fmt: skip
        return {"csrf_token": csrf}

    @app.delete("/v1/session", status_code=204)
    def logout(request: Request, response: Response, who: Who, tx: Db) -> None:
        auth.logout(tx, request.cookies["antibody_session"])
        response.delete_cookie("antibody_session", path="/")

    @app.get("/v1/me")
    def me(who: Who) -> dict[str, Any]:
        return {
            "principal_id": who.principal_id,
            "tenant": who.tenant_id,
            "roles": sorted(who.roles),
        }

    @app.post("/v1/runs", status_code=201)
    async def create_run(
        request: body.CreateRun, http: Request, who: Caller, key: Key, service: Svc
    ) -> JSONResponse:
        who.require("run.create")

        def prepare() -> tuple[releases.Route, Bundle, Bundle | None, dict[str, list[Document]]]:
            with service.db.tx() as tx:
                recent = one(
                    tx, "SELECT count(*) AS n FROM runs WHERE tenant_id = %s "
                    "AND principal_id = %s AND created_at > now() - interval '1 minute'",
                    who.tenant_id, who.principal_id,
                )  # fmt: skip
                if recent is not None and recent["n"] >= service.runs_per_minute:
                    metrics.REJECTED.labels("user_limit").inc()
                    raise HTTPException(429, "TOO_MANY_QUESTIONS", {"Retry-After": "60"})
                chosen = releases.route(
                    tx, who.tenant_id, who.principal_id, stable_only=request.profile == "stable"
                )
                bundle = intake.load_bundle(tx, who.tenant_id, chosen.bundle_digest)
                shadow = (
                    intake.load_bundle(tx, who.tenant_id, chosen.shadow_digest)
                    if chosen.shadow_digest else None
                )  # fmt: skip
                documents = {
                    b.corpus_revision: intake.load_documents(tx, who.tenant_id, b.corpus_revision)
                    for b in (bundle, shadow) if b is not None
                }  # fmt: skip
                return chosen, bundle, shadow, documents

        payload = request.model_dump(mode="json")

        def replayed() -> tuple[int, dict[str, Any]] | None:
            with service.db.tx() as tx:
                row = one(
                    tx, "SELECT 1 FROM commands WHERE tenant_id = %s AND principal_id = %s "
                    "AND operation = 'run.create' AND idempotency_key = %s",
                    who.tenant_id, who.principal_id, key,
                )  # fmt: skip
                if row is None:
                    return None
                return idempotent(tx, who, "run.create", key, payload, lambda: (500, {}))

        # Answer a retry without paying for a second generation.
        if (earlier := await asyncio.to_thread(replayed)) is not None:
            return JSONResponse(earlier[1], earlier[0])
        chosen, bundle, shadow, documents = await asyncio.to_thread(prepare)

        def run(selected: Bundle) -> Trace:
            corpus = documents[selected.corpus_revision]
            return service.assistant.run(selected, corpus, request.input, request.task_time)

        trace = await service.generate(lambda: run(bundle))

        def persist() -> tuple[int, dict[str, Any]]:
            with service.db.tx() as tx:
                # Rights may have ended while the model was busy; such an answer is not kept or shown.
                auth.resolve(tx, http.cookies["antibody_session"]).principal.require("run.create")

                def store() -> tuple[int, dict[str, Any]]:
                    run_id = intake.record_run(
                        tx, who, bundle.digest, request.input, request.task_time, chosen.cohort,
                        trace,
                    )  # fmt: skip
                    return 201, {"run_id": run_id, "answer": trace.answer, "error": trace.error}

                return idempotent(tx, who, "run.create", key, payload, store)

        status, content = await asyncio.to_thread(persist)
        if shadow is not None:
            service.executor.submit(
                copy_context().run,
                _shadow,
                service,
                who.tenant_id,
                content["run_id"],
                chosen,
                trace,
                lambda: run(shadow),
            )
        return JSONResponse(content, status)

    @app.get("/v1/runs/{run_id}")
    def get_run(run_id: str, who: Who, tx: Db) -> Any:
        who.require("run.read")
        row = intake.get_run(tx, who, run_id)
        shown = {k: v for k, v in row.items() if k != "tenant_id"}
        return {**shown, "allowed_actions": intake.run_actions(tx, who, run_id)}

    @app.post("/v1/feedback", status_code=201)
    def create_feedback(request: body.CreateFeedback, who: Who, key: Key, tx: Db) -> JSONResponse:
        return command(tx, who, "feedback.create", key, request.model_dump(), lambda: (
            intake.submit_feedback(tx, who, request.run_id, request.reason,
                                   request.proposed_correction, request.evidence_ref,
                                   personal=request.personal)))  # fmt: skip

    @app.get("/v1/incidents")
    def incidents(
        who: Who, tx: Db, status: str | None = None, severity: str | None = None,
        task: str | None = None, cursor: str | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 25, counts: bool = False,
    ) -> dict[str, Any]:  # fmt: skip
        who.require("incident.read")
        before = _decode_cursor(cursor) if cursor else None
        rows = intake.list_incidents(
            tx, who.tenant_id, status=status, severity=severity, task=task, before=before,
            limit=limit + 1,
        )  # fmt: skip
        page = rows[:limit]
        last = page[-1] if len(rows) > limit else None
        return {
            "items": page,
            "next_cursor": _encode_cursor(last["created_at"], last["incident_id"])
            if last
            else None,
            **({"counts": intake.count_incidents(tx, who.tenant_id)} if counts else {}),
        }

    @app.post("/v1/incidents/{incident_id}/truth-reviews", status_code=201)
    def truth_review(
        incident_id: str, request: body.TruthReview, who: Who, key: Key, tx: Db
    ) -> JSONResponse:
        reference = request.reference.as_outcome() if request.reference else None
        payload = {"incident": incident_id, **request.model_dump(mode="json")}
        return command(tx, who, "truth.review", key, payload, lambda: (
            intake.review_truth(tx, who, incident_id, request.verdict, reference,
                                request.evidence_ref, request.rationale)))  # fmt: skip

    @app.post("/v1/incidents/{incident_id}/close", status_code=201)
    def close_incident(
        incident_id: str, request: body.CloseIncident, who: Who, key: Key, tx: Db
    ) -> JSONResponse:
        payload = {"close": incident_id, **request.model_dump()}
        return command(tx, who, "truth.review", key, payload,
                       lambda: resolution.close(tx, who, incident_id, request.rationale))  # fmt: skip

    @app.post("/v1/incidents/{incident_id}/duplicate", status_code=201)
    def join_incident(
        incident_id: str, request: body.JoinIncident, who: Who, key: Key, tx: Db
    ) -> JSONResponse:
        payload = {"duplicate": incident_id, **request.model_dump()}
        return command(tx, who, "truth.review", key, payload,
                       lambda: resolution.join(tx, who, incident_id, request.canonical_id))  # fmt: skip

    @app.post("/v1/diagnoses", status_code=202)
    def create_diagnosis(request: body.CreateDiagnosis, who: Who, key: Key, tx: Db) -> JSONResponse:
        return command(tx, who, "diagnosis.create", key, request.model_dump(), lambda: (
            investigation.plan_diagnosis(tx, who, request.incident_id, request.baseline_digest,
                                         request.trusted, request.control_runs)), 202)  # fmt: skip

    @app.get("/v1/incidents/{incident_id}")
    def get_case(incident_id: str, who: Who, tx: Db) -> dict[str, Any]:
        who.require("incident.read")
        return cases.get_case(tx, who, incident_id)

    @app.get("/v1/diagnoses/{diagnosis_id}")
    def get_diagnosis(diagnosis_id: str, who: Who, tx: Db) -> Any:
        who.require("incident.read")
        row = one(
            tx, "SELECT diagnosis_id, incident_id, job_id, status, baseline_digest, plan, causes, "
            "reproduction FROM diagnoses WHERE tenant_id = %s AND diagnosis_id = %s",
            who.tenant_id, diagnosis_id,
        )  # fmt: skip
        if row is None:
            raise errors.NotFound("DIAGNOSIS_NOT_FOUND")
        comparisons = tx.execute(
            "SELECT intervention, changed_fields, target_recovered, reverted_failure, "
            "controls_passed, controls_total, detail FROM comparisons "
            "WHERE tenant_id = %s AND diagnosis_id = %s ORDER BY intervention",
            (who.tenant_id, diagnosis_id),
        ).fetchall()
        return {**row, "comparisons": comparisons}

    @app.post("/v1/attributions", status_code=202)
    def create_attribution(
        request: body.CreateAttribution, who: Who, key: Key, tx: Db
    ) -> JSONResponse:
        return command(tx, who, "attribution.create", key, request.model_dump(), lambda: (
            investigation.plan_attribution(tx, who, request.diagnosis_id, request.retrieval_budget,
                                           request.top_k, request.pooled_with, request.algorithm,
                                           request.checkpoints)), 202)  # fmt: skip

    @app.get("/v1/attributions/{attribution_id}")
    def get_attribution(attribution_id: str, who: Who, tx: Db) -> Any:
        who.require("incident.read")
        row = one(
            tx, "SELECT attribution_id, diagnosis_id, job_id, dataset_revision, config "
            "FROM attributions WHERE tenant_id = %s AND attribution_id = %s",
            who.tenant_id, attribution_id,
        )  # fmt: skip
        if row is None:
            raise errors.NotFound("ATTRIBUTION_NOT_FOUND")
        candidates = tx.execute(
            "SELECT c.*, e.prompt, e.answer FROM attribution_candidates c "
            "JOIN dataset_members m ON m.tenant_id = c.tenant_id AND m.revision = %s "
            "AND m.example_id = c.example_id "
            "JOIN examples e ON e.tenant_id = m.tenant_id AND e.example_id = m.example_id "
            "AND e.example_revision = m.example_revision "
            "WHERE c.tenant_id = %s AND c.attribution_id = %s AND c.harm_rank <= %s "
            "ORDER BY c.harm_rank",
            (row["dataset_revision"], who.tenant_id, attribution_id, row["config"]["top_k"]),
        ).fetchall()
        for item in candidates:
            item["record_sha256"] = patches.record_sha256(item["prompt"], item["answer"])
            del item["tenant_id"], item["attribution_id"]
        return {**row, "candidates": patches.merge_equivalent(candidates)}

    @app.get("/v1/patches/{patch_id}/preview")
    def preview_patch(patch_id: str, who: Who, tx: Db) -> dict[str, Any]:
        who.require("incident.read")
        return patches.preview(tx, who.tenant_id, patch_id)

    @app.post("/v1/patches", status_code=201)
    def create_patch(request: body.CreatePatch, who: Who, key: Key, tx: Db) -> JSONResponse:
        if (request.items is None) == (request.changes is None):
            raise errors.Invalid("ITEMS_OR_CHANGES", "supply exactly one of items and changes")
        if request.items is None and (request.pooled_with or request.teach_answers):
            raise errors.Invalid("DATASET_ONLY", "only label changes can cover several incidents")

        def propose() -> dict[str, Any]:
            if request.items is not None:
                return patches.propose_dataset_patch(
                    tx,
                    who,
                    request.incident_id,
                    request.parent_revision,
                    request.items,
                    pooled_with=request.pooled_with,
                    teach_answers=request.teach_answers,
                )
            assert request.changes is not None
            return patches.propose_configuration_patch(
                tx, who, request.incident_id, request.parent_revision, request.changes
            )

        return command(tx, who, "patch.create", key, request.model_dump(), propose)

    @app.get("/v1/patches/{patch_id}")
    def get_patch(patch_id: str, who: Who, tx: Db) -> Any:
        who.require("patch.read")
        row = one(
            tx, "SELECT patch_id, incident_id, kind, parent_revision, digest, status, author, "
            "changes, result_revision, expires_at FROM patches "
            "WHERE tenant_id = %s AND patch_id = %s",
            who.tenant_id, patch_id,
        )  # fmt: skip
        if row is None:
            raise errors.NotFound("PATCH_NOT_FOUND")
        return row

    @app.post("/v1/patches/{patch_id}/reviews", status_code=201)
    def review_patch(
        patch_id: str, request: body.ReviewPatch, who: Who, key: Key, tx: Db
    ) -> JSONResponse:
        payload = {"patch": patch_id, **request.model_dump()}
        return command(tx, who, "patch.review", key, payload, lambda: (
            patches.review(tx, who, patch_id, request.digest, request.decision,
                           request.statement)))  # fmt: skip

    @app.post("/v1/patches/{patch_id}/apply", status_code=201)
    def apply_patch(patch_id: str, who: Who, key: Key, tx: Db) -> JSONResponse:
        """Turn an approved configuration patch into a candidate."""
        return command(tx, who, "patch.create", key, {"apply": patch_id},
                       lambda: patches.apply(tx, who, patch_id))  # fmt: skip

    @app.post("/v1/training-runs", status_code=202)
    def create_training(request: body.CreateTraining, who: Who, key: Key, tx: Db) -> JSONResponse:
        return command(tx, who, "training.create", key, request.model_dump(), lambda: (
            investigation.plan_training(tx, who, request.patch_id, request.config.model_dump(),
                                        request.seed, request.method)), 202)  # fmt: skip

    @app.post("/v1/evaluations", status_code=202)
    def create_evaluation(
        request: body.CreateEvaluation, who: Who, key: Key, tx: Db, service: Svc
    ) -> JSONResponse:
        version = service.policy.gate.version
        return command(tx, who, "evaluation.create", key, request.model_dump(), lambda: (
            investigation.plan_evaluation(tx, who, request.candidate_id, version)), 202)  # fmt: skip

    @app.get("/v1/deployment")
    def get_deployment(who: Who, tx: Db) -> dict[str, Any]:
        who.require("report.read")
        row = releases.deployment(tx, who.tenant_id)
        history = tx.execute(
            "SELECT generation, candidate_id, stage, reason, window_evidence, occurred_at "
            "FROM stage_history WHERE tenant_id = %s ORDER BY generation DESC LIMIT 50",
            (who.tenant_id,),
        ).fetchall()
        recoveries = tx.execute(
            "SELECT recovery_id, candidate_id, from_generation, restored_digest, reason, "
            "triggered_at, routed_at, verified_at, verification FROM recoveries "
            "WHERE tenant_id = %s ORDER BY triggered_at DESC LIMIT 20",
            (who.tenant_id,),
        ).fetchall()
        window = (
            asdict(releases.stage_window(tx, who.tenant_id, row)) if row["candidate_id"] else None
        )
        hidden = ("tenant_id", "salt")
        return {
            **{k: v for k, v in row.items() if k not in hidden},
            "window": window, "assignment": releases.assignment(tx, who.tenant_id, row), "history": history, "recoveries": recoveries,
        }  # fmt: skip

    @app.get("/v1/drift")
    def drift(who: Who, tx: Db) -> dict[str, Any]:
        who.require("report.read")
        found = monitoring.latest(tx, who.tenant_id)
        if found is None:
            raise errors.NotFound("NO_DRIFT_CHECK_YET")
        return dict(found)

    @app.get("/v1/conduct")
    def reviewing(who: Who, tx: Db) -> dict[str, Any]:
        who.require("audit.read")
        found = conduct.latest(tx, who.tenant_id)
        if found is None:
            raise errors.NotFound("NO_CONDUCT_CHECK_YET")
        return dict(found)

    @app.post("/v1/releases", status_code=201)
    def advance(
        request: body.AdvanceRelease, who: Who, key: Key, expected: Generation, tx: Db, service: Svc
    ) -> JSONResponse:
        payload = {"generation": expected, **request.model_dump()}
        return command(tx, who, "release.advance", key, payload, lambda: (
            releases.advance(tx, who, request.candidate_id, request.evaluation_id, expected,
                             service.policy.stage)))  # fmt: skip

    @app.post("/v1/releases/rollback", status_code=201)
    def rollback(
        request: body.Rollback, who: Who, key: Key, expected: Generation, tx: Db
    ) -> JSONResponse:
        payload = {"generation": expected, **request.model_dump()}
        return command(tx, who, "release.rollback", key, payload,
                       lambda: releases.begin_rollback(tx, who, request.reason, expected))  # fmt: skip

    @app.post("/v1/recoveries/{recovery_id}/retry", status_code=202)
    def retry_recovery(recovery_id: str, who: Who, key: Key, tx: Db) -> JSONResponse:
        return command(tx, who, "release.rollback", key, {"recovery_id": recovery_id},
                       lambda: releases.retry_recovery(tx, who, recovery_id), 202)  # fmt: skip

    @app.get("/v1/reports/{evaluation_id}")
    def report(evaluation_id: str, who: Who, tx: Db) -> Any:
        who.require("report.read")
        row = one(
            tx, "SELECT evaluation_id, candidate_id, suite, policy_version, evidence, decision "
            "FROM evaluations WHERE tenant_id = %s AND evaluation_id = %s",
            who.tenant_id, evaluation_id,
        )  # fmt: skip
        if row is None:
            raise errors.NotFound("EVALUATION_NOT_FOUND")
        transitions = tx.execute(
            "SELECT suite, slice, baseline_pass, candidate_pass, count(*) AS cases "
            "FROM case_results WHERE tenant_id = %s AND evaluation_id = %s "
            "GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4",
            (who.tenant_id, evaluation_id),
        ).fetchall()
        return {**row, "transitions": transitions}

    @app.get("/v1/my-reports")
    def get_own_reports(who: Who, tx: Db) -> dict[str, Any]:
        who.require("feedback.create")
        return {"items": views.own_reports(tx, who)}

    @app.get("/v1/regressions")
    def get_regressions(who: Who, tx: Db) -> dict[str, Any]:
        who.require("incident.read")
        return {"items": views.regressions(tx, who)}

    @app.get("/v1/training-runs")
    def get_training_runs(who: Who, tx: Db) -> dict[str, Any]:
        who.require("report.read")
        return {"items": views.training_runs(tx, who)}

    @app.get("/v1/deployment/shadow")
    def get_shadow(who: Who, tx: Db) -> dict[str, Any]:
        who.require("incident.read")
        return views.shadow_differences(tx, who)

    @app.get("/v1/health")
    def get_health(who: Who, tx: Db, request: Request) -> dict[str, Any]:
        who.require("job.read")
        # The adapter this API process answered with last. A worker holds its own model.
        model = request.app.state.service.last_load()
        return {**telemetry.tenant_health(tx, who.tenant_id), "model": model}

    @app.get("/v1/jobs/{job_id}")
    def get_job(job_id: str, who: Who, tx: Db) -> Any:
        who.require("job.read")
        row = one(
            tx, "SELECT job_id, kind, status, attempts, max_attempts, epoch, lease_until, progress,"
            " result, error, created_at, finished_at FROM jobs WHERE tenant_id = %s AND job_id = %s",
            who.tenant_id, job_id,
        )  # fmt: skip
        if row is None:
            raise errors.NotFound("JOB_NOT_FOUND")
        return row

    @app.post("/v1/jobs/{job_id}/cancel", status_code=202)
    def cancel_job(job_id: str, who: Who, key: Key, tx: Db) -> JSONResponse:
        def action() -> dict[str, Any]:
            status = jobs.cancel(tx, who.tenant_id, job_id)
            audit(tx, who, "job.cancel", job_id)
            return {"job_id": job_id, "status": status}

        return command(tx, who, "job.cancel", key, {"job": job_id}, action, 202)

    @app.get("/v1/events")
    async def events(
        request: Request, who: Who, service: Svc,
        last_event_id: Annotated[int, Header(alias="Last-Event-ID", ge=0)] = 0,
    ) -> StreamingResponse:  # fmt: skip
        who.require("incident.read")
        if service.streams.get(who.tenant_id, 0) >= SSE_LIMIT_PER_TENANT:
            raise HTTPException(429, "TOO_MANY_STREAMS")
        token = request.cookies["antibody_session"]
        return StreamingResponse(
            _stream(request, service, who, token, last_event_id), media_type="text/event-stream"
        )


async def _stream(
    request: Request, service: Service, who: Principal, token: str, cursor: int
) -> AsyncIterator[str]:
    """Poll the event log. The log is the source of truth, so a dropped client loses nothing.

    Nothing is queued per client: a slow reader falls behind in the log. Past ``SSE_MAX_BACKLOG``,
    or with a position the log does not hold, it is told to reload and continues from the end.

    The session is resolved on every poll, which ends the stream soon after revocation.
    """

    def poll(after: int) -> list[dict[str, Any]]:
        with service.db.tx() as tx:
            auth.resolve(tx, token).principal.require("incident.read")
            # A transaction still open may hold an earlier place, so events wait for it to end.
            return tx.execute(
                "SELECT sequence, aggregate, aggregate_id, kind, revision, occurred_at, payload "
                "FROM events WHERE tenant_id = %(tenant)s "
                "AND txid < pg_snapshot_xmin(pg_current_snapshot()) AND (%(after)s = 0 OR "
                "(txid, sequence) > (SELECT txid, sequence FROM events WHERE tenant_id = %(tenant)s "
                "AND sequence = %(after)s)) ORDER BY txid, sequence LIMIT %(limit)s",
                {"tenant": who.tenant_id, "after": after, "limit": SSE_BATCH},
            ).fetchall()

    def resume(after: int) -> int | None:
        """The end of the log if the reader cannot continue from its position, else None."""
        with service.db.tx() as tx:
            auth.resolve(tx, token).principal.require("incident.read")
            row = tx.execute(
                "WITH log AS (SELECT txid, sequence FROM events WHERE tenant_id = %(tenant)s "
                "AND txid < pg_snapshot_xmin(pg_current_snapshot())), "
                "place AS (SELECT txid, sequence FROM log WHERE sequence = %(after)s) "
                "SELECT (SELECT sequence FROM log ORDER BY txid DESC, sequence DESC LIMIT 1) AS last,"
                " EXISTS (SELECT 1 FROM place) AS known, "
                "(SELECT count(*) FROM (SELECT 1 FROM log WHERE NOT EXISTS (SELECT 1 FROM place) "
                " OR (txid, sequence) > (SELECT txid, sequence FROM place) LIMIT %(most)s) b) AS behind",
                {"tenant": who.tenant_id, "after": after, "most": SSE_MAX_BACKLOG + 1},
            ).fetchone()  # fmt: skip
        assert row is not None
        if (after == 0 or row["known"]) and row["behind"] <= SSE_MAX_BACKLOG:
            return None
        return int(row["last"] or 0)

    service.streams[who.tenant_id] = service.streams.get(who.tenant_id, 0) + 1
    quiet_since, behind = time.monotonic(), True
    try:
        while not await request.is_disconnected():
            try:
                end = await asyncio.to_thread(resume, cursor) if behind else None
                if end is not None:
                    cursor = end
                    yield f"id: {cursor}\nevent: resync\ndata: {{}}\n\n"
                rows = await asyncio.to_thread(poll, cursor)
            except (auth.Unauthenticated, Forbidden):
                yield "event: closed\ndata: {}\n\n"
                return
            for row in rows:
                cursor = row["sequence"]
                data = json.dumps(jsonable_encoder(row), separators=(",", ":"))
                yield f"id: {cursor}\ndata: {data}\n\n"
            if rows:
                quiet_since = time.monotonic()
            elif time.monotonic() - quiet_since > SSE_HEARTBEAT_SECONDS:
                quiet_since = time.monotonic()
                yield ": keep-alive\n\n"
            behind = len(rows) == SSE_BATCH
            if not behind:
                await asyncio.sleep(SSE_POLL_SECONDS)
    finally:
        service.streams[who.tenant_id] -= 1


def _shadow(
    service: Service, tenant: str, run_id: str, chosen: releases.Route, stable: Trace,
    work: Callable[[], Trace],
) -> None:  # fmt: skip
    """Run the candidate on the same input after the user has the stable answer. Never raises."""
    try:
        trace = work()
        with service.db.tx() as tx:
            tx.execute(
                "INSERT INTO shadow_results VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                (
                    tenant, run_id, chosen.shadow_candidate, trace.outcome() == stable.outcome(),
                    psycopg.types.json.Jsonb(asdict(trace)), chosen.control,
                ),
            )  # fmt: skip
    except Exception:  # a shadow failure must not affect the request that triggered it
        metrics.SHADOW_FAILURES.inc()
        log.exception("shadow run failed for %s", run_id)


CONSOLE_POLICY = (
    "default-src 'none'; script-src 'self'; worker-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self'; font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'"
)


def mount_web(app: FastAPI, directory: Path) -> None:
    """Serve the built interface from the API's origin, so cookies stay same-site."""

    class Web(StaticFiles):
        async def get_response(self, path: str, scope: Any) -> Response:
            response = await super().get_response(path, scope)
            response.headers["Content-Security-Policy"] = CONSOLE_POLICY
            hashed = path.startswith("assets/")
            response.headers["Cache-Control"] = (
                "public, max-age=31536000, immutable" if hashed else "no-cache"
            )
            return response

    app.mount("/", Web(directory=directory, html=True))


def from_environment() -> FastAPI:
    import os

    from antibody import profile
    from antibody.assistant.runtime import LocalModel
    from antibody.cli import home
    from antibody.ml.lm import base_model_dir
    from antibody.store.db import database_url

    def build() -> Service:
        policy = releases.load_policy(
            Path(os.environ.get("ANTIBODY_POLICY", "configs/release.yaml"))
        )
        allowed = profile.current()
        model = LocalModel(home() / "artifacts", base_model_dir(), allowed.threads)
        return Service(
            Database(database_url),
            model,
            policy,
            allowed.runs_per_minute,
            lambda: model.last_load,
        )

    # Plain HTTP is only acceptable on loopback; everything else keeps Secure cookies.
    insecure = os.environ.get("ANTIBODY_INSECURE_COOKIES") == "1"
    app = create_app(build, secure_cookies=not insecure)
    web = Path(os.environ.get("ANTIBODY_WEB", "web/dist"))
    if web.is_dir():
        mount_web(app, web)
    return app
