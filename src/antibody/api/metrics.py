"""Prometheus instruments. Labels are bounded: no tenant, user, prompt or record identifiers."""

from __future__ import annotations

from fastapi import Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.2, 0.5, 1, 2.5, 5, 10, 30, 60)

LATENCY = Histogram(
    "antibody_request_seconds", "Request duration", ("method", "route", "status"), buckets=BUCKETS
)
QUEUE_WAIT = Histogram("antibody_generation_queue_seconds", "Wait for the model", buckets=BUCKETS)
REJECTED = Counter("antibody_rejected_total", "Requests refused under load", ("reason",))
SHADOW_FAILURES = Counter("antibody_shadow_failures_total", "Shadow runs that raised")


def render() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
