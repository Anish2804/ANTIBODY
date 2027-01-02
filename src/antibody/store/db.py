"""PostgreSQL access: role-scoped connections and checksum-verified migrations."""

from __future__ import annotations

import hashlib
import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from importlib import resources
from pathlib import Path
from typing import Any, Literal, LiteralString, cast

from prometheus_client import Histogram
from psycopg import Connection, sql
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

Row = dict[str, Any]
Tx = Connection[Row]
Role = Literal["antibody_app", "antibody_worker", "antibody_evaluator"]
WAIT = Histogram(
    "antibody_database_wait_seconds", "Wait for a free database connection",
    buckets=(0.001, 0.005, 0.02, 0.1, 0.5, 2, 5),
)  # fmt: skip
# A connection is replaced after this time, and the new one needs a login that is still valid.
CONNECTION_SECONDS = 600.0


def database_url() -> str:
    """The owner's URL, or that of an expiring login if a file holds one."""
    if file := os.environ.get("ANTIBODY_DATABASE_URL_FILE"):
        return Path(file).read_text().strip()
    url = os.environ.get("ANTIBODY_DATABASE_URL")
    if not url:
        raise RuntimeError("set ANTIBODY_DATABASE_URL")
    return url


def migrate(connection: Tx) -> list[str]:
    """Apply pending migrations in one transaction. An edited, already applied file is an error."""
    applied: list[str] = []
    with connection.transaction():
        connection.execute("SELECT pg_advisory_xact_lock(727001)")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(name text PRIMARY KEY, sha256 text NOT NULL)"
        )
        known = {r["name"]: r["sha256"] for r in connection.execute("TABLE schema_migrations")}
        files = resources.files("antibody.store.migrations").iterdir()
        for file in sorted((f for f in files if f.name.endswith(".sql")), key=lambda f: f.name):
            text = file.read_text(encoding="utf-8")
            digest = hashlib.sha256(text.encode()).hexdigest()
            if file.name in known:
                if known[file.name] != digest:
                    raise RuntimeError(f"migration {file.name} changed after it was applied")
                continue
            connection.execute(text)
            connection.execute("INSERT INTO schema_migrations VALUES (%s, %s)", (file.name, digest))
            applied.append(file.name)
    return applied


class Database:
    """A pool whose connections run as one restricted role."""

    def __init__(
        self, url: str | Callable[[], str], role: Role = "antibody_app", *, size: int = 8
    ) -> None:
        """A function instead of a URL is asked again for every new connection."""

        def configure(connection: Connection[Any]) -> None:
            connection.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
            connection.execute("SET statement_timeout = '10s'")
            connection.commit()

        self._pool = ConnectionPool(
            url, min_size=1, max_size=size, timeout=5, open=True, configure=configure,
            max_lifetime=CONNECTION_SECONDS,
            kwargs={"row_factory": dict_row},
        )  # fmt: skip

    @contextmanager
    def tx(self) -> Iterator[Tx]:
        asked = time.perf_counter()
        with self._pool.connection() as connection:
            WAIT.observe(time.perf_counter() - asked)
            yield cast(Tx, connection)

    def close(self) -> None:
        self._pool.close()


def one(tx: Tx, query: LiteralString, *parameters: Any) -> Row | None:
    return tx.execute(query, parameters).fetchone()
