"""Change the database twice, go back to the moment between the changes, and compare.

Uses a marker tenant in the service database and removes both it and the recovered copy afterwards.
"""

from __future__ import annotations

import json
import os
import secrets
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import backup
import psycopg
from psycopg import sql

OUT = Path(__file__).parents[1] / "evidence/point-in-time.json"


def main() -> None:
    url = os.environ["ANTIBODY_DATABASE_URL"]
    first, second = (f"drill_{secrets.token_hex(4)}" for _ in range(2))
    copy = f"antibody_drill_{secrets.token_hex(4)}"
    started = time.perf_counter()
    stem = backup.create(url)
    backed_up = time.perf_counter() - started
    with psycopg.connect(url, autocommit=True) as owner:
        try:
            owner.execute("INSERT INTO tenants (tenant_id) VALUES (%s)", (first,))
            time.sleep(1)
            row = owner.execute("SELECT clock_timestamp()").fetchone()
            assert row is not None
            moment: datetime = row[0]
            time.sleep(1)
            owner.execute("INSERT INTO tenants (tenant_id) VALUES (%s)", (second,))
            started = time.perf_counter()
            backup.recover(moment, url, copy)
            recovered = time.perf_counter() - started
            with psycopg.connect(urlsplit(url)._replace(path=f"/{copy}").geturl()) as past:
                found = {
                    str(r[0])
                    for r in past.execute(
                        "SELECT tenant_id FROM tenants WHERE tenant_id = ANY(%s)",
                        ([first, second],),
                    )
                }
                events = past.execute("SELECT count(*) FROM events").fetchone()
            now = owner.execute("SELECT count(*) FROM events").fetchone()
            size = owner.execute("SELECT pg_database_size(current_database())").fetchone()
        finally:
            owner.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(copy))
            )
            owner.execute("DELETE FROM tenants WHERE tenant_id = ANY(%s)", ([first, second],))
    assert events
    assert now
    assert size
    result = {
        "change_before_the_moment_is_back": first in found,
        "change_after_the_moment_is_gone": second not in found,
        "events_in_copy_and_source": [events[0], now[0]],
        "database_mib": round(size[0] / 2**20),
        "seconds": {"backup": round(backed_up, 1), "recovery": round(recovered, 1)},
        "log_is_archived_at_least_every_minutes": 10,
    }
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))
    for kind in ("dump", "tar", "base"):
        (backup.FOLDER / f"{stem}.{kind}.gpg").unlink()
    if not (found == {first} and events[0] == now[0]):
        raise SystemExit("the recovered database is not the one of that moment")


main()
