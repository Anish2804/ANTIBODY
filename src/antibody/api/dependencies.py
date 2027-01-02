"""What every route shares: process-wide state, the caller, a transaction and replayable commands."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from typing import Annotated, Any

from fastapi import Depends, Header, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from antibody import tracing
from antibody.api import metrics
from antibody.assistant.pipeline import Assistant, Trace
from antibody.assistant.runtime import Generator
from antibody.domain.access import Forbidden, Principal
from antibody.services import auth, releases
from antibody.services.ledger import idempotent
from antibody.store.db import Database, Tx

GENERATION_QUEUE = 8
# One generator answers about one question a second; a single user may take half of it.
RUNS_PER_MINUTE = 30
GENERATION_DEADLINE_SECONDS = 60.0


class Service:
    """Process-wide state: the pool, the model queue and the release policy."""

    def __init__(
        self, db: Database, generator: Generator, policy: releases.ReleasePolicy,
        runs_per_minute: int = RUNS_PER_MINUTE,
        last_load: Callable[[], dict[str, Any] | None] = lambda: None,
    ) -> None:  # fmt: skip
        self.db = db
        self.runs_per_minute = runs_per_minute
        self.last_load = last_load
        self.assistant = Assistant(generator)
        self.policy = policy
        # One model means one generation at a time. The slots bound how many callers may wait.
        self.executor = ThreadPoolExecutor(1, thread_name_prefix="generate")
        self.slots = asyncio.Semaphore(GENERATION_QUEUE)
        # An upload of the largest size takes several times its length in memory while it is parsed.
        self.uploads = asyncio.Semaphore(1)
        self.streams: dict[str, int] = {}

    async def generate(self, work: Callable[[], Trace]) -> Trace:
        if self.slots.locked():
            metrics.REJECTED.labels("generation_queue").inc()
            raise HTTPException(429, "GENERATION_QUEUE_FULL", {"Retry-After": "5"})
        async with self.slots:
            queued = time.perf_counter()

            def timed() -> Trace:
                waited = time.perf_counter() - queued
                metrics.QUEUE_WAIT.observe(waited)
                tracing.event("generator free", waited_seconds=round(waited, 4))
                return work()

            # The executor's thread does not inherit the context that holds the current span.
            loop = asyncio.get_running_loop()
            future = loop.run_in_executor(self.executor, copy_context().run, timed)
            try:
                return await asyncio.wait_for(future, GENERATION_DEADLINE_SECONDS)
            except TimeoutError:
                metrics.REJECTED.labels("generation_deadline").inc()
                raise HTTPException(504, "GENERATION_DEADLINE") from None


async def _service(request: Request) -> Service:
    """A coroutine, because the framework sends every plain function through a worker thread."""
    service: Service = request.app.state.service
    return service


def _tx(service: Annotated[Service, Depends(_service)]) -> Iterator[Tx]:
    with service.db.tx() as tx:
        yield tx


Svc = Annotated[Service, Depends(_service)]
# Function scope commits before the response is sent, so a client never sees an uncommitted 201.
Db = Annotated[Tx, Depends(_tx, scope="function")]
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]


def _principal(request: Request, tx: Db) -> Principal:
    token = request.cookies.get("antibody_session")
    if not token:
        raise auth.Unauthenticated("SESSION_REQUIRED")
    session = auth.resolve(tx, token)
    if request.method not in ("GET", "HEAD") and not session.csrf_matches(
        request.headers.get("X-CSRF-Token", "")
    ):
        raise Forbidden("csrf")
    return session.principal


Who = Annotated[Principal, Depends(_principal, scope="function")]


def _caller(request: Request, service: Svc) -> Principal:
    """Authenticate and give the connection back, for requests that go on to wait for the model."""
    with service.db.tx() as tx:
        return _principal(request, tx)


Caller = Annotated[Principal, Depends(_caller)]


def command(
    tx: Tx, who: Principal, permission: str, key: str, payload: Any,
    action: Callable[[], dict[str, Any]], status: int = 201,
) -> JSONResponse:  # fmt: skip
    who.require(permission)
    code, content = idempotent(tx, who, permission, key, payload, lambda: (status, action()))
    return JSONResponse(jsonable_encoder(content), code)
