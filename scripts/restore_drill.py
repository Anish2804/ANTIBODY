"""Back up the service database and model files, restore both beside the originals and compare.

Writes the archives to $ANTIBODY_HOME/backups and never changes the source.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tarfile
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psycopg

from antibody.ml import lm, training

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


def files(folder: Path) -> dict[str, str]:
    found = sorted(p for p in folder.rglob("*") if p.is_file())
    return {str(p.relative_to(folder)): lm.file_sha256(p) for p in found}


def unusable(url: str, artifacts: Path) -> list[str]:
    """Adapters that a bundle in this database names and this folder cannot supply intact."""
    with psycopg.connect(url) as connection:
        named = connection.execute(
            "SELECT DISTINCT content->>'adapter_path', content->>'adapter_sha256' FROM bundles "
            "WHERE content->>'adapter_path' IS NOT NULL ORDER BY 1"
        ).fetchall()
    broken = []
    for path, digest in named:
        try:
            state = training.verify_checkpoint(artifacts / path)
        except (FileNotFoundError, RuntimeError):
            broken.append(path)
            continue
        if state["sha256"]["adapter.safetensors"] != digest:
            broken.append(path)
    return broken


def restore_files(url: str, source: Path, archive: Path) -> dict[str, Any]:
    """Restore into an empty folder, then lose every adapter there and recover them."""
    started = time.perf_counter()
    with tarfile.open(archive, "w") as tar:
        tar.add(source, arcname=".")
    archive.chmod(0o600)
    saved = time.perf_counter()
    with tempfile.TemporaryDirectory(dir=archive.parent) as scratch:
        copy = Path(scratch)
        with tarfile.open(archive) as tar:
            tar.extractall(copy, filter="data")
        restored = time.perf_counter()
        same = files(source) == files(copy)
        missing_before = unusable(url, copy)
        for path in copy.rglob("adapter.safetensors"):
            path.unlink()
        noticed = unusable(url, copy)
        with tarfile.open(archive) as tar:
            tar.extractall(copy, filter="data")
        recovered = unusable(url, copy) == missing_before
    return {
        "files": len(files(source)), "files_bytes": archive.stat().st_size,
        "files_backup_seconds": round(saved - started, 2),
        "files_restore_seconds": round(restored - saved, 2),
        "files_identical": same, "adapters_unusable_after_restore": missing_before,
        "missing_adapters_noticed": len(noticed), "missing_adapters_recovered": recovered,
    }  # fmt: skip


def main() -> None:
    url = os.environ["ANTIBODY_DATABASE_URL"]
    name = urlsplit(url).path.lstrip("/")
    scratch = f"restore_drill_{os.getpid()}"
    folder = Path(os.environ.get("ANTIBODY_HOME", ".antibody")) / "backups"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    archive = folder / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}.dump"

    before = fingerprint(url)
    started = time.perf_counter()
    # Files are written before a row names them, so the database goes first.
    dump = subprocess.run([*COMPOSE, "pg_dump", "-U", "antibody", "-Fc", name],
                          capture_output=True, check=True).stdout  # fmt: skip
    archive.write_bytes(dump)
    archive.chmod(0o600)
    dumped = time.perf_counter()
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{scratch}"')
        try:
            subprocess.run(
                [*COMPOSE, "pg_restore", "-U", "antibody", "--exit-on-error", "-d", scratch],
                input=archive.read_bytes(), check=True,
            )  # fmt: skip
            restored = time.perf_counter()
            copy_url = url.rsplit("/", 1)[0] + "/" + scratch
            after = fingerprint(copy_url)
            artifacts = restore_files(
                copy_url, folder.parent / "artifacts", archive.with_suffix(".tar")
            )
        finally:
            admin.execute(f'DROP DATABASE "{scratch}" WITH (FORCE)')
    result = {
        "tables": len(before["tables"]),
        "rows": sum(count for count, _ in before["tables"].values()),
        "archive_bytes": len(dump),
        "backup_seconds": round(dumped - started, 2),
        "restore_seconds": round(restored - dumped, 2),
        **{f"{part}_identical": before[part] == after[part] for part in before},
        **artifacts,
    }
    (ROOT / "evidence/restore-drill.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))
    if (
        not all(v for k, v in result.items() if k.endswith("_identical"))
        or result["adapters_unusable_after_restore"]
        or not result["missing_adapters_noticed"]
        or not result["missing_adapters_recovered"]
    ):
        raise SystemExit("the restored copy differs or is unusable")


main()
