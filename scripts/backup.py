"""Create an encrypted backup of the database and the model files, or restore one into an empty place.

python scripts/backup.py create
python scripts/backup.py restore 20270101T120000Z antibody_restored .antibody/artifacts-restored
"""

from __future__ import annotations

import argparse
import os
import subprocess
import tarfile
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
from psycopg import sql

from antibody.store import backup

ROOT = Path(__file__).parents[1]
HOME = Path(os.environ.get("ANTIBODY_HOME", ".antibody"))
FOLDER = HOME / "backups"
COMPOSE = ["docker", "compose", "-f", str(ROOT / "infra/compose.yaml"), "exec", "-T", "db"]


def create(url: str) -> str:
    """Files are written before a row names them, so the database goes first."""
    FOLDER.mkdir(parents=True, exist_ok=True, mode=0o700)
    key, stem = backup.key_file(HOME), f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    name = urlsplit(url).path.lstrip("/")
    # Readable copies exist only in this folder, which is removed even when a step fails.
    with tempfile.TemporaryDirectory(dir=FOLDER) as scratch:
        dump, files = Path(scratch, f"{stem}.dump"), Path(scratch, f"{stem}.tar")
        with dump.open("wb") as handle:
            subprocess.run([*COMPOSE, "pg_dump", "-U", "antibody", "-Fc", name], stdout=handle,
                           check=True)  # fmt: skip
        with tarfile.open(files, "w") as tar:
            tar.add(HOME / "artifacts", arcname=".")
        for plain in (dump, files):
            sealed = backup.seal(plain, key)
            sealed.rename(FOLDER / sealed.name)
    return stem


def restore_database(stem: str, url: str, name: str) -> dict[str, int]:
    """Create ``name`` from the backup. Deletions made after the backup are repeated in it."""
    key = backup.key_file(HOME)
    with tempfile.TemporaryDirectory(dir=FOLDER) as scratch:
        dump = Path(scratch, "dump")
        backup.unseal(FOLDER / f"{stem}.dump.gpg", key, dump)
        with psycopg.connect(url, autocommit=True) as admin:
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        with dump.open("rb") as handle:
            subprocess.run([*COMPOSE, "pg_restore", "-U", "antibody", "--exit-on-error", "-d", name],
                           stdin=handle, check=True)  # fmt: skip
    with psycopg.connect(urlsplit(url)._replace(path=f"/{name}").geturl()) as owner:
        # Transaction numbers of the old server mean nothing here; restored events come first.
        owner.execute("ALTER TABLE events DISABLE TRIGGER immutable")
        owner.execute("UPDATE events SET txid = '0'")
        owner.execute("ALTER TABLE events ENABLE TRIGGER immutable")
        return backup.repeat_deletions(owner, HOME)


def restore_files(stem: str, target: Path) -> None:
    with tempfile.TemporaryDirectory(dir=FOLDER) as scratch:
        plain = Path(scratch, "tar")
        backup.unseal(FOLDER / f"{stem}.tar.gpg", backup.key_file(HOME), plain)
        target.mkdir(parents=True, exist_ok=True)
        with tarfile.open(plain) as tar:
            tar.extractall(target, filter="data")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    steps = parser.add_subparsers(dest="step", required=True)
    steps.add_parser("create")
    back = steps.add_parser("restore")
    back.add_argument("stem")
    back.add_argument("database", help="name of a database that does not exist yet")
    back.add_argument("folder", type=Path, help="empty folder for the model files")
    args = parser.parse_args()
    url = os.environ["ANTIBODY_DATABASE_URL"]
    if args.step == "create":
        stem = create(url)
        removed = backup.remove_old(FOLDER, datetime.now(UTC))
        print(f"backup {stem} in {FOLDER}; {len(removed)} old files removed")
        return
    if args.folder.exists() and any(args.folder.iterdir()):
        raise SystemExit(f"{args.folder} is not empty")
    print("deleted again:", restore_database(args.stem, url, args.database))
    restore_files(args.stem, args.folder)


if __name__ == "__main__":
    main()
