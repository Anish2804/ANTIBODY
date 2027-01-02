"""Password login, server-side sessions and CSRF tokens. Only digests of tokens are stored."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError

from antibody.domain.access import PERMISSIONS, Principal
from antibody.services.errors import Invalid, ServiceError
from antibody.services.ledger import audit, new_id
from antibody.store.db import Tx, one

SESSION_HOURS = 8
MIN_PASSWORD = 12
MAX_FAILURES = 10
FAILURE_WINDOW_MINUTES = 15

_hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
# Verified when the login is unknown, so response time does not reveal which logins exist.
_DECOY = _hasher.hash(secrets.token_hex(16))


class Unauthenticated(ServiceError):
    pass


class TooManyAttempts(ServiceError):
    pass


def record_failure(tx: Tx, tenant: str, name: str) -> None:
    """Runs in its own transaction, because the one that refused the login is rolled back."""
    tx.execute("INSERT INTO login_failures (tenant_id, login) VALUES (%s, %s)", (tenant, name))
    tx.execute(
        "INSERT INTO audit (tenant_id, principal_id, action, subject, detail) "
        "SELECT m.tenant_id, p.principal_id, 'session.refused', p.principal_id, '{}' "
        "FROM principals p JOIN memberships m USING (principal_id) "
        "WHERE m.tenant_id = %s AND p.login = %s",
        (tenant, name),
    )


@dataclass(frozen=True, slots=True)
class Session:
    principal: Principal
    csrf_sha256: str

    def csrf_matches(self, token: str) -> bool:
        return hmac.compare_digest(_digest(token), self.csrf_sha256)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def provision(tx: Tx, tenant: str, login: str, password: str, roles: list[str]) -> str:
    """Operator command: create a principal with roles in one tenant."""
    if unknown := set(roles) - PERMISSIONS.keys():
        raise Invalid("UNKNOWN_ROLE", ", ".join(sorted(unknown)))
    if len(password) < MIN_PASSWORD:
        raise Invalid("PASSWORD_TOO_SHORT", f"use at least {MIN_PASSWORD} characters")
    principal_id = new_id("prn")
    tx.execute("INSERT INTO tenants (tenant_id) VALUES (%s) ON CONFLICT DO NOTHING", (tenant,))
    tx.execute(
        "INSERT INTO principals (principal_id, login, password_hash) VALUES (%s, %s, %s)",
        (principal_id, login, _hasher.hash(password)),
    )
    tx.execute(
        "INSERT INTO memberships (tenant_id, principal_id, roles) VALUES (%s, %s, %s)",
        (tenant, principal_id, roles),
    )
    return principal_id


def login(
    tx: Tx, tenant: str, name: str, password: str, previous: str | None = None
) -> tuple[str, str]:
    """Return a new session token and CSRF token. The browser's previous session ends."""
    recent = one(
        tx,
        "SELECT count(*) AS n FROM login_failures WHERE tenant_id = %s AND login = %s "
        "AND failed_at > now() - make_interval(mins => %s)",
        tenant, name, FAILURE_WINDOW_MINUTES,
    )  # fmt: skip
    if recent is not None and recent["n"] >= MAX_FAILURES:
        raise TooManyAttempts("TOO_MANY_ATTEMPTS")
    row = one(
        tx,
        "SELECT p.principal_id, p.password_hash, m.roles FROM principals p "
        "JOIN memberships m USING (principal_id) WHERE p.login = %s AND m.tenant_id = %s "
        "AND p.active AND (m.expires_at IS NULL OR m.expires_at > now())",
        name, tenant,
    )  # fmt: skip
    try:
        _hasher.verify(row["password_hash"] if row else _DECOY, password)
    except VerificationError:
        raise Unauthenticated("BAD_CREDENTIALS") from None
    if row is None:
        raise Unauthenticated("BAD_CREDENTIALS")
    if previous is not None:
        logout(tx, previous)
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    tx.execute(
        "INSERT INTO sessions (token_sha256, csrf_sha256, principal_id, tenant_id, expires_at) "
        "VALUES (%s, %s, %s, %s, now() + make_interval(hours => %s))",
        (_digest(token), _digest(csrf), row["principal_id"], tenant, SESSION_HOURS),
    )
    who = Principal(row["principal_id"], tenant, frozenset(row["roles"]))
    audit(tx, who, "session.created", row["principal_id"])
    return token, csrf


def resolve(tx: Tx, token: str) -> Session:
    """Roles are read on every request, so a revoked membership takes effect immediately."""
    row = one(
        tx,
        "SELECT s.principal_id, s.tenant_id, s.csrf_sha256, m.roles FROM sessions s "
        "JOIN principals p USING (principal_id) "
        "JOIN memberships m USING (tenant_id, principal_id) "
        "WHERE s.token_sha256 = %s AND s.revoked_at IS NULL AND s.expires_at > now() "
        "AND p.active AND (m.expires_at IS NULL OR m.expires_at > now())",
        _digest(token),
    )
    if row is None:
        raise Unauthenticated("SESSION_INVALID")
    who = Principal(row["principal_id"], row["tenant_id"], frozenset(row["roles"]))
    return Session(who, row["csrf_sha256"])


def logout(tx: Tx, token: str) -> None:
    tx.execute("UPDATE sessions SET revoked_at = now() WHERE token_sha256 = %s", (_digest(token),))
