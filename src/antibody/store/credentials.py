"""Database logins that expire, one kind for each process.

The owning role creates them and keeps the schema. A process receives a login that may only act as its own roles, so
it cannot return to the owner's rights. The URL goes to a file, because a renewed file reaches a running process and an
environment variable does not.
"""

from __future__ import annotations

import hashlib
import os
import secrets
from pathlib import Path
from urllib.parse import quote, urlsplit

from psycopg import sql

from antibody.store.db import Tx

ROLES = {"api": ("antibody_app",), "worker": ("antibody_worker", "antibody_evaluator")}


def _prefix(owner: Tx) -> str:
    """Logins belong to the whole server, so the name ties each to the database it was made for."""
    return f"antibody_login_{hashlib.sha256(owner.info.dbname.encode()).hexdigest()[:8]}_"


def location(home: Path, process: str) -> Path:
    """A folder for each, because a container that mounts a single file never sees its replacement."""
    return home / "logins" / process / "database-url"


def issue(owner: Tx, url: str, process: str, hours: float) -> str:
    """A new login for ``process``. Earlier ones stay valid until their own end, so a change is seamless."""
    remove_expired(owner)
    name = f"{_prefix(owner)}{process}_{secrets.token_hex(4)}"
    password = secrets.token_urlsafe(32)
    row = owner.execute(
        "SELECT clock_timestamp() + make_interval(secs => %s) AS at", (hours * 3600,)
    ).fetchone()
    assert row is not None
    # NOINHERIT: without SET ROLE the login can do nothing at all.
    owner.execute(
        sql.SQL(
            "CREATE ROLE {} LOGIN NOINHERIT PASSWORD {} VALID UNTIL {} CONNECTION LIMIT 20"
        ).format(sql.Identifier(name), sql.Literal(password), sql.Literal(row["at"].isoformat()))
    )
    for role in ROLES[process]:
        owner.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(role), sql.Identifier(name)))
    parts = urlsplit(url)
    place = parts.netloc.rpartition("@")[2]
    return parts._replace(netloc=f"{name}:{quote(password)}@{place}").geturl()


def remove_expired(owner: Tx) -> list[str]:
    """PostgreSQL checks the end only when a connection opens, so open ones are closed here."""
    return _drop(owner, sql.SQL("rolvaliduntil < clock_timestamp()"))


def revoke(owner: Tx, process: str) -> list[str]:
    """End every login of this kind now, including its open connections."""
    return _drop(
        owner, sql.SQL("rolname LIKE {}").format(sql.Literal(f"{_prefix(owner)}{process}\\_%"))
    )


def _drop(owner: Tx, condition: sql.Composable) -> list[str]:
    query = sql.SQL("SELECT rolname FROM pg_roles WHERE rolname LIKE {} AND {} ORDER BY 1")
    found = owner.execute(
        query.format(sql.Literal(_prefix(owner).replace("_", "\\_") + "%"), condition)
    )
    names = [row["rolname"] for row in found.fetchall()]
    for name in names:
        owner.execute(sql.SQL("ALTER ROLE {} NOLOGIN").format(sql.Identifier(name)))
        owner.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = %s", (name,)
        )
        owner.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(name)))
    return names


def save(path: Path, url: str) -> None:
    """Replace the file in one step: a process may read it at any moment."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    staging = path.with_suffix(".staging")
    descriptor = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write(url)
    staging.replace(path)
