"""Training attempts that nothing refers to any more.

An interrupted training continues in a new directory, because the old worker may still be writing.
The directory it left is a copy that no bundle uses. It is only listed, until an operator asks for
its deletion.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import psycopg

# What a quarantined job wrote stays for whoever looks into why it kept failing.
ENDED = ("SUCCEEDED", "FAILED_FINAL", "CANCELLED")


def find(owner: psycopg.Connection[Any], artifacts: Path, days: int) -> list[str]:
    """Attempts of trainings that ended ``days`` ago, relative to ``artifacts``.

    A directory the database does not know is never listed: it may belong to another installation.
    """
    if days < 1:
        raise ValueError("a superseded worker may still be writing: wait at least one day")
    ended = owner.execute(
        "SELECT t.train_run_id FROM train_runs t JOIN jobs j USING (tenant_id, job_id) "
        "WHERE j.status = ANY(%s) AND j.finished_at < now() - make_interval(days => %s)",
        (list(ENDED), days),
    ).fetchall()
    used = {
        Path(path)
        for (path,) in owner.execute(
            "SELECT content->>'adapter_path' FROM bundles WHERE content->>'adapter_path' IS NOT NULL "
            "UNION SELECT path FROM artifacts "
            "UNION SELECT mark->>'path' FROM train_lineage, jsonb_array_elements(checkpoints) mark"
        ).fetchall()
    }
    found = [
        attempt.relative_to(artifacts)
        for (run,) in ended
        for attempt in sorted((artifacts / "training" / run).glob("attempt-*"))
        if attempt.is_dir() and not attempt.is_symlink()
    ]
    return [str(a) for a in found if not any(path.is_relative_to(a) for path in used)]


def delete(owner: psycopg.Connection[Any], artifacts: Path, days: int) -> list[str]:
    chosen = find(owner, artifacts, days)
    for attempt in chosen:
        shutil.rmtree(artifacts / attempt)
    return chosen
