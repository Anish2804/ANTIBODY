"""Back up the service database, restore it beside the original and compare the two.

Writes the archive to $ANTIBODY_HOME/backups and never changes the source database.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psycopg

ROOT = Path(__file__).parents[1]
COMPOSE = ["docker", "compose", "-f", str(ROOT / "infra/compose.yaml"), "exec", "-T", "db"]


def fingerprint(url: str) -> dict[str, Any]:
    """Row count and order-free content hash per table, plus grants and triggers."""
    with psycopg.connect(url) as connection:
        tables = connection.execute(
            "SELECT format('%I.%I', schemaname, tablename) FROM pg_tables "
            "WHERE schemaname IN ('public', 'evaluator') ORDER BY 1"
        ).fetchall()
        content = {}
        for (table,) in tables:
            rows = connection.execute(f"SELECT t::text FROM {table} t").fetchall()  # noqa: S608
            digest = hashlib.sha256("\n".join(sorted(r[0] for r in rows)).encode())
            content[table] = [len(rows), digest.hexdigest()]
        grants = connection.execute(
            "SELECT table_schema, table_name, grantee, privilege_type "
            "FROM information_schema.role_table_grants WHERE grantee LIKE 'antibody\\_%' ORDER BY 1,2,3,4"
        ).fetchall()
        triggers = connection.execute(
            "SELECT tgrelid::regclass::text, tgname FROM pg_trigger WHERE NOT tgisinternal ORDER BY 1,2"
        ).fetchall()
    return {"tables": content, "grants": grants, "triggers": triggers}


def main() -> None:
    url = os.environ["ANTIBODY_DATABASE_URL"]
    name = urlsplit(url).path.lstrip("/")
    scratch = f"restore_drill_{os.getpid()}"
    folder = Path(os.environ.get("ANTIBODY_HOME", ".antibody")) / "backups"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    archive = folder / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}.dump"

    before = fingerprint(url)
    started = time.perf_counter()
    dump = subprocess.run([*COMPOSE, "pg_dump", "-U", "antibody", "-Fc", name],  # noqa: S603
                          capture_output=True, check=True).stdout  # fmt: skip
    archive.write_bytes(dump)
    archive.chmod(0o600)
    dumped = time.perf_counter()
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{scratch}"')
        try:
            subprocess.run(  # noqa: S603
                [*COMPOSE, "pg_restore", "-U", "antibody", "--exit-on-error", "-d", scratch],
                input=archive.read_bytes(), check=True,
            )  # fmt: skip
            restored = time.perf_counter()
            after = fingerprint(url.rsplit("/", 1)[0] + "/" + scratch)
        finally:
            admin.execute(f'DROP DATABASE "{scratch}" WITH (FORCE)')
    result = {
        "tables": len(before["tables"]),
        "rows": sum(count for count, _ in before["tables"].values()),
        "archive_bytes": len(dump),
        "backup_seconds": round(dumped - started, 2),
        "restore_seconds": round(restored - dumped, 2),
        **{f"{part}_identical": before[part] == after[part] for part in before},
    }
    (ROOT / "evidence/restore-drill.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))
    if not all(v for k, v in result.items() if k.endswith("_identical")):
        raise SystemExit("restored database differs")


main()
