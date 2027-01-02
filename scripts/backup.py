"""Create an encrypted backup of the database and the model files, or restore one into an empty place.

python scripts/backup.py create
python scripts/backup.py recover 2027-01-02T10:00:00+00:00 antibody_recovered
python scripts/backup.py restore 20270101T120000Z antibody_restored .antibody/artifacts-restored
"""

from __future__ import annotations

import argparse
import os
import secrets
import subprocess
import tarfile
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
from psycopg import sql

from antibody.store import backup

ROOT = Path(__file__).parents[1]
HOME = Path(os.environ.get("ANTIBODY_HOME", ".antibody"))
FOLDER = HOME / "backups"
SOCKET = "/tmp"  # noqa: S108  inside the recovery container, which nobody else enters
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
        # The whole server as it is now. With the archived log it can be rolled forward to any later moment.
        base = Path(scratch, f"{stem}.base")
        with base.open("wb") as handle:
            subprocess.run([*COMPOSE, "pg_basebackup", "-U", "antibody", "-D", "-", "-Ft", "-X", "none",
                            "-z", "--checkpoint=fast"], stdout=handle, check=True)  # fmt: skip
        for plain in (dump, files, base):
            sealed = backup.seal(plain, key)
            sealed.rename(FOLDER / sealed.name)
    return stem


def restore_database(stem: str, url: str, name: str) -> dict[str, int]:
    """Create ``name`` from the backup. Deletions made after the backup are repeated in it."""
    key = backup.key_file(HOME)
    with tempfile.TemporaryDirectory(dir=FOLDER) as scratch:
        dump = Path(scratch, "dump")
        backup.unseal(FOLDER / f"{stem}.dump.gpg", key, dump)
        return load_dump(dump, url, name)


def load_dump(dump: Path, url: str, name: str) -> dict[str, int]:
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
        return backup.repeat_deletions(owner, HOME) | backup.reconcile(owner)


def recover(moment: datetime, url: str, name: str) -> dict[str, int]:
    """Create ``name`` as the database was at ``moment``, from the newest earlier base backup."""
    made = {
        datetime.strptime(p.name.split(".")[0], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC): p
        for p in FOLDER.glob("*.base.gpg")
    }
    earlier = [at for at in made if at < moment]
    if not earlier:
        raise SystemExit("no base backup is older than that moment")
    # The newest log file is archived only when it is full or ten minutes old.
    psql = [*COMPOSE, "psql", "-U", "antibody", "-qtAc"]
    last = subprocess.run([*psql, "SELECT pg_walfile_name(pg_switch_wal())"], check=True,
                          capture_output=True, text=True).stdout.strip()  # fmt: skip
    for _ in range(60):
        if not subprocess.run([*COMPOSE, "test", "-f", f"/wal/{last}.gz"]).returncode:
            break
        time.sleep(0.5)
    else:
        raise SystemExit(f"log file {last} was not archived; see the database's own log")
    image = subprocess.run([*COMPOSE[:-3], "config", "--images", "db"], check=True,
                           capture_output=True, text=True).stdout.strip()  # fmt: skip
    scratch_server = f"antibody-recovery-{secrets.token_hex(4)}"
    inside = ["docker", "exec", scratch_server]
    settings = (
        "restore_command = 'gunzip -c /wal/%f.gz > %p'\n"
        f"recovery_target_time = '{moment.isoformat()}'\nrecovery_target_action = 'promote'\n"
        "archive_mode = off\n"
    )
    script = (
        "tar -xzf /work/base -C /work/data && rm /work/base && touch /work/data/recovery.signal "
        '&& printf "%s" "$SETTINGS" >> /work/data/postgresql.auto.conf '
        "&& exec postgres -D /work/data -c listen_addresses= -c unix_socket_directories=/tmp "
        "-c hba_file=/work/data/pg_hba.conf -c ssl=off"
    )
    with tempfile.TemporaryDirectory(dir=FOLDER) as folder:
        base, dump = Path(folder, "base"), Path(folder, "dump")
        backup.unseal(made[max(earlier)], backup.key_file(HOME), base)
        Path(folder, "data").mkdir(mode=0o700)
        subprocess.run(
            ["docker", "run", "--rm", "--detach", "--name", scratch_server, "--network", "none",
             "--user", f"{os.getuid()}:{os.getgid()}", "--group-add", "70", "--env", f"SETTINGS={settings}",
             "--memory", "1g", "--volume", "antibody_wal:/wal:ro", "--volume", f"{Path(folder).resolve()}:/work",
             "--entrypoint", "sh", image, "-euc", script],
            check=True, stdout=subprocess.DEVNULL,
        )  # fmt: skip
        try:
            ready = [*inside, "psql", "-h", SOCKET, "-U", "antibody", "-qtAc",
                     "SELECT pg_is_in_recovery()"]  # fmt: skip
            for _ in range(240):
                asked = subprocess.run(ready, capture_output=True, text=True)
                if asked.stdout.strip() == "f":
                    break
                time.sleep(0.5)
            else:
                logs = subprocess.run(["docker", "logs", "--tail", "5", scratch_server],
                                      capture_output=True, text=True)  # fmt: skip
                raise SystemExit(f"recovery did not finish:\n{logs.stderr}")
            source = urlsplit(url).path.lstrip("/")
            with dump.open("wb") as handle:
                subprocess.run([*inside, "pg_dump", "-h", SOCKET, "-U", "antibody", "-Fc", source],
                               stdout=handle, check=True)  # fmt: skip
        finally:
            subprocess.run(
                ["docker", "stop", "--time", "2", scratch_server], stdout=subprocess.DEVNULL
            )
        return load_dump(dump, url, name)


def restore_files(stem: str, target: Path, source: Path = FOLDER) -> None:
    with tempfile.TemporaryDirectory(dir=source) as scratch:
        plain = Path(scratch, "tar")
        backup.unseal(source / f"{stem}.tar.gpg", backup.key_file(HOME), plain)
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
    past = steps.add_parser("recover", help="the database as it was at one moment")
    past.add_argument(
        "moment", type=datetime.fromisoformat, help="with a time zone, 2027-01-02T10:00:00+00:00"
    )
    past.add_argument("database", help="name of a database that does not exist yet")
    args = parser.parse_args()
    url = os.environ["ANTIBODY_DATABASE_URL"]
    if args.step == "create":
        stem = create(url)
        removed = backup.remove_old(FOLDER, datetime.now(UTC))
        subprocess.run([*COMPOSE, "find", "/wal", "-type", "f", "-mtime", f"+{backup.KEEP_DAYS}",
                        "-delete"], check=True)  # fmt: skip
        print(f"backup {stem} in {FOLDER}; {len(removed)} old files removed")
        return
    if args.step == "recover":
        if args.moment.tzinfo is None:
            raise SystemExit("give the moment with a time zone")
        print("deleted again and settled:", recover(args.moment, url, args.database))
        return
    if args.folder.exists() and any(args.folder.iterdir()):
        raise SystemExit(f"{args.folder} is not empty")
    print("deleted again and settled:", restore_database(args.stem, url, args.database))
    restore_files(args.stem, args.folder)


if __name__ == "__main__":
    main()
