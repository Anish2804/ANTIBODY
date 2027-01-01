"""OpenTelemetry spans of requests, answer stages and jobs.

Without ``OTEL_EXPORTER_OTLP_ENDPOINT`` no provider is installed and every span is a no-op. Spans carry
route templates, kinds, counts and identifiers, never the text of a question or an answer.
"""

from __future__ import annotations

import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager

from opentelemetry import propagate, trace
from opentelemetry.trace import Span, SpanKind, Status, StatusCode

_tracer = trace.get_tracer("antibody")


def start(service: str) -> bool:
    """Export spans to the collector named by the standard variable, if there is one."""
    if not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return False
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(timeout=3)))
    trace.set_tracer_provider(provider)
    return True


@contextmanager
def span(
    name: str, kind: SpanKind = SpanKind.INTERNAL, parent: Mapping[str, str] | None = None,
    **attributes: str | int | float,
) -> Iterator[Span]:  # fmt: skip
    """A failed span names the class of the error only: messages may quote the input."""
    context = propagate.extract(parent) if parent else None
    with _tracer.start_as_current_span(
        name, context, kind, attributes, record_exception=False, set_status_on_exception=False
    ) as current:
        try:
            yield current
        except BaseException as error:
            current.set_status(Status(StatusCode.ERROR, type(error).__name__))
            raise


def event(name: str, **attributes: str | int | float) -> None:
    trace.get_current_span().add_event(name, attributes)


def identifier() -> str | None:
    """The trace identifier of the current span, if spans are recorded."""
    context = trace.get_current_span().get_span_context()
    return format(context.trace_id, "032x") if context.is_valid else None


def carrier() -> dict[str, str]:
    """What another process needs to continue this trace. Empty if spans are not recorded."""
    found: dict[str, str] = {}
    propagate.inject(found)
    return {k: v for k, v in found.items() if k == "traceparent"}
