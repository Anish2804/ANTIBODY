"""Spans cross the process boundary and carry no text of users."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from antibody import tracing
from tests.test_api import Session, World, reuse_password_hash
from tests.test_lab_api import EXAMPLE, client, operator, start, upload, world

pytestmark = pytest.mark.db
__all__ = ["client", "operator", "reuse_password_hash", "world"]


@pytest.fixture
def spans(monkeypatch: pytest.MonkeyPatch) -> Iterator[InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(tracing, "_tracer", provider.get_tracer("test"))
    yield exporter
    provider.shutdown()


def test_a_job_continues_the_trace_of_its_request(
    spans: InMemorySpanExporter, operator: Session, world: World, client: TestClient
) -> None:
    dataset = upload(operator, EXAMPLE.read_bytes())["dataset_id"]
    spans.clear()
    start(operator, dataset)
    world.drain()
    finished = {s.name: s for s in spans.get_finished_spans()}
    request, job = finished["POST /v1/lab/experiments"], finished["job lab"]
    assert request.context
    assert job.context
    assert job.parent
    assert job.context.trace_id == request.context.trace_id
    assert job.parent.span_id == request.context.span_id
    assert job.attributes
    assert float(str(job.attributes["waited_seconds"])) >= 0
    names = [e.name for e in job.events]
    assert {"stage", "lab.fit", "job.succeeded"} <= set(names)


def test_a_failure_names_the_error_and_not_its_message(spans: InMemorySpanExporter) -> None:
    with pytest.raises(ValueError, match="secret"), tracing.span("work"):
        raise ValueError("secret text of a user")
    (span,) = spans.get_finished_spans()
    assert span.status.description == "ValueError"
    assert "secret" not in span.to_json()


def test_without_a_collector_nothing_is_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    assert tracing.start("x") is False
    with tracing.span("work") as span:
        assert not span.is_recording()
        assert tracing.identifier() is None
        assert tracing.carrier() == {}
    assert isinstance(trace.get_current_span(), trace.NonRecordingSpan)
