"""Roles and the operations each may perform."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


class Forbidden(PermissionError):
    pass


PERMISSIONS: Mapping[str, frozenset[str]] = {
    "reporter": frozenset({"run.create", "run.read", "feedback.create"}),
    "adjudicator": frozenset({"run.read", "incident.read", "truth.review"}),
    "ml_operator": frozenset(
        {
            "run.create", "run.read", "incident.read", "diagnosis.create", "attribution.create",
            "patch.create", "training.create", "evaluation.create", "job.read", "job.cancel",
            "report.read", "lab.use", "lab.read",
        }
    ),
    "patch_reviewer": frozenset(
        {"incident.read", "patch.read", "patch.review", "job.read", "lab.read"}
    ),
    "evaluator": frozenset({"evaluation.execute", "labels.read", "job.read", "report.read"}),
    "release_maintainer": frozenset(
        {"release.advance", "release.rollback", "report.read", "job.read", "incident.read"}
    ),
    "auditor": frozenset(
        {"run.read", "incident.read", "patch.read", "job.read", "report.read", "audit.read",
         "lab.read"}
    ),
}  # fmt: skip


@dataclass(frozen=True, slots=True)
class Principal:
    """Resolved from the session, never from a request body."""

    principal_id: str
    tenant_id: str
    roles: frozenset[str]

    def may(self, permission: str) -> bool:
        return any(permission in PERMISSIONS.get(role, frozenset()) for role in self.roles)

    def require(self, permission: str) -> None:
        if not self.may(permission):
            raise Forbidden(permission)
