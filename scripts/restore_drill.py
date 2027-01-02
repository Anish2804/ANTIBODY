"""Back up the service database and model files, restore both beside the originals and compare.

The encrypted archives stay in $ANTIBODY_HOME/backups. In the source, only what is due for deletion is removed.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import backup
import psycopg

from antibody.ml import lm, training
from antibody.store import backup as store

ROOT = Path(__file__).parents[1]


def fingerprint(url: str) -> dict[str, Any]:
    """Row count and order-free content hash per table, plus grants and triggers."""
    with psycopg.connect(url) as connection:
        tables = connection.execute(
            "SELECT format('%I.%I', schemaname, tablename) FROM pg_tables "
            "WHERE schemaname IN ('public', 'evaluator') ORDER BY 1"
        ).fetchall()
        content = {}
        for (table,) in tables:
            if table == "public.sessions":
                continue  # a restore ends every session
            # Transaction numbers belong to one server and are reset by a restore.
            rows = connection.execute(
                f"SELECT (to_jsonb(t) - 'txid')::text FROM {table} t"  # noqa: S608
            ).fetchall()
            digest = hashlib.sha256("\n".join(sorted(r[0] for r in rows)).encode())
            content[table] = [len(rows), digest.hexdigest()]
        grants = connection.execute(
            "SELECT table_schema, table_name, grantee, privilege_type "
            "FROM information_schema.role_table_grants WHERE grantee LIKE 'antibody\\_%' UNION "
            "SELECT table_schema, table_name || '.' || column_name, grantee, privilege_type "
            "FROM information_schema.role_column_grants WHERE grantee LIKE 'antibody\\_%' "
            "ORDER BY 1,2,3,4"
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


def restored_files(url: str, stem: str) -> dict[str, Any]:
    """Restore into an empty folder, then lose every adapter there and recover them."""
    source = backup.HOME / "artifacts"
    with tempfile.TemporaryDirectory(dir=backup.FOLDER) as scratch:
        copy = Path(scratch)
        started = time.perf_counter()
        backup.restore_files(stem, copy)
        seconds = time.perf_counter() - started
        same = files(source) == files(copy)
        missing_before = unusable(url, copy)
        for path in copy.rglob("adapter.safetensors"):
            path.unlink()
        noticed = unusable(url, copy)
        backup.restore_files(stem, copy)
        recovered = unusable(url, copy) == missing_before
    return {
        "files": len(files(source)),
        "files_bytes": (backup.FOLDER / f"{stem}.tar.gpg").stat().st_size,
        "files_restore_seconds": round(seconds, 2),
        "files_identical": same, "adapters_unusable_after_restore": missing_before,
        "missing_adapters_noticed": len(noticed), "missing_adapters_recovered": recovered,
    }  # fmt: skip


def refuses_damage(stem: str) -> bool:
    """One changed byte in the middle of the encrypted database must stop a restore."""
    sealed = bytearray((backup.FOLDER / f"{stem}.dump.gpg").read_bytes())
    sealed[len(sealed) // 2] ^= 1
    with tempfile.TemporaryDirectory(dir=backup.FOLDER) as scratch:
        damaged, target = Path(scratch, "damaged.gpg"), Path(scratch, "plain")
        damaged.write_bytes(sealed)
        try:
            store.unseal(damaged, store.key_file(backup.HOME), target)
        except ValueError:
            return not target.exists()
    return False


def main() -> None:
    url = os.environ["ANTIBODY_DATABASE_URL"]
    scratch = f"restore_drill_{os.getpid()}"
    with psycopg.connect(url) as owner:
        # Otherwise the restored copy would rightly lack what is already due for deletion.
        store.repeat_deletions(owner, backup.HOME)
        running = owner.execute(
            "SELECT count(*) FROM jobs WHERE status IN "
            "('LEASED', 'RUNNING', 'CHECKPOINTED', 'CANCEL_REQUESTED')"
        ).fetchone()
    if running is None or running[0]:
        raise SystemExit("a job is running; its state would rightly differ in the copy")
    before = fingerprint(url)
    started = time.perf_counter()
    stem = backup.create(url)
    saved = time.perf_counter()
    try:
        backup.restore_database(stem, url, scratch)
        restored = time.perf_counter()
        copy_url = urlsplit(url)._replace(path=f"/{scratch}").geturl()
        after = fingerprint(copy_url)
        artifacts = restored_files(copy_url, stem)
    finally:
        with psycopg.connect(url, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{scratch}" WITH (FORCE)')
    result = {
        "tables": len(before["tables"]),
        "rows": sum(count for count, _ in before["tables"].values()),
        "archive_bytes": (backup.FOLDER / f"{stem}.dump.gpg").stat().st_size,
        "backup_seconds": round(saved - started, 2),
        "restore_seconds": round(restored - saved, 2),
        **{f"{part}_identical": before[part] == after[part] for part in before},
        "damaged_archive_refused": refuses_damage(stem),
        **artifacts,
    }
    (ROOT / "evidence/restore-drill.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))
    if (
        not all(v for k, v in result.items() if k.endswith(("_identical", "_refused")))
        or result["adapters_unusable_after_restore"]
        or not result["missing_adapters_noticed"]
        or not result["missing_adapters_recovered"]
    ):
        raise SystemExit("the restored copy differs or is unusable")


main()
