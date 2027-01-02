"""What makes a backup safe to keep: it is encrypted, it ends, and a restore repeats the deletions made since."""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg

from antibody.services import retention

KEEP_DAYS = 30
NAME = re.compile(r"(\d{8}T\d{6}Z)\.(dump|tar|base)(\.gpg)?")


def key_file(home: Path) -> Path:
    """Created once. Without it no backup can be read, so it has to be kept apart from them."""
    path = home / "private" / "backup.key"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
            handle.write(secrets.token_urlsafe(48))
    return path


def _gpg(key: Path, *command: str, **options: Any) -> subprocess.CompletedProcess[bytes]:
    with tempfile.TemporaryDirectory() as home:
        run = ["gpg", "--homedir", home, "--batch", "--quiet", "--pinentry-mode", "loopback",
               "--passphrase-file", str(key), *command]  # fmt: skip
        return subprocess.run(run, check=True, capture_output=True, **options)  # noqa: S603


def seal(source: Path, key: Path) -> Path:
    """Encrypt ``source`` and remove the readable file."""
    target = source.with_name(source.name + ".gpg")
    target.touch(0o600)
    _gpg(key, "--yes", "--symmetric", "--cipher-algo", "AES256", "--compress-algo", "none",
         "--output", str(target), str(source))  # fmt: skip
    source.unlink()
    return target


def unseal(source: Path, key: Path, target: Path) -> None:
    """Fails on a wrong key and on a changed file, and then leaves nothing behind."""
    target.touch(0o600)
    try:
        _gpg(key, "--yes", "--output", str(target), "--decrypt", str(source))
    except subprocess.CalledProcessError as error:
        target.unlink(missing_ok=True)
        raise ValueError(f"{source.name} is damaged or the key is wrong") from error


def remove_old(folder: Path, now: datetime, days: int = KEEP_DAYS) -> list[str]:
    """Other files in the folder are not ours to delete."""
    removed = []
    for path in sorted(folder.iterdir()):
        found = NAME.fullmatch(path.name)
        if found is None:
            continue
        made = datetime.strptime(found[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        if made < now - timedelta(days=days):
            path.unlink()
            removed.append(path.name)
    return removed


def note_erasure(home: Path, tenant: str, principal: str) -> None:
    """Kept outside the database, because a restored database has forgotten it."""
    path = home / "private" / "erasures.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    line = json.dumps(
        {"tenant": tenant, "principal": principal, "at": datetime.now(UTC).isoformat()}
    )
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "w") as handle:
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def repeat_deletions(owner: psycopg.Connection[Any], home: Path) -> dict[str, int]:
    """Erase again whoever was erased, and whatever is past its retention period by now."""
    path = home / "private" / "erasures.jsonl"
    lines = path.read_text().splitlines() if path.exists() else []
    people = {(r["tenant"], r["principal"]) for r in map(json.loads, lines)}
    runs = sum(retention.erase(owner, *person)["runs"] for person in sorted(people))
    return {"people": len(people), "runs": runs + retention.expire(owner)["runs"]}


def reconcile(owner: psycopg.Connection[Any]) -> dict[str, int]:
    """Settle what was going on when the copy was made, before anybody writes to it.

    Sessions of that time end, so that rights removed since cannot be used. A job that ran then
    starts again under a new epoch, and a worker that still holds it cannot store its result.
    """
    sessions = owner.execute("DELETE FROM sessions").rowcount
    cancelled = owner.execute(
        "UPDATE jobs SET status = 'CANCELLED', epoch = epoch + 1, worker = NULL, lease_until = NULL, "
        "finished_at = now() WHERE status = 'CANCEL_REQUESTED'"
    ).rowcount
    jobs = owner.execute(
        "UPDATE jobs SET status = 'FAILED_RETRYABLE', epoch = epoch + 1, worker = NULL, "
        "lease_until = NULL, available_at = now(), error = 'interrupted; the database was restored' "
        "WHERE status IN ('LEASED', 'RUNNING', 'CHECKPOINTED')"
    ).rowcount
    return {"sessions_ended": sessions, "jobs_restarted": jobs, "jobs_cancelled": cancelled}
