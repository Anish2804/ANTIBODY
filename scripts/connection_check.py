"""Try to reach the database as an impostor would want it: unencrypted, under another name, with another authority."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import psycopg

ROOT = Path(__file__).parents[1]


def refused(url: str, **options: str) -> str:
    try:
        psycopg.connect(url, connect_timeout=5, **options).close()  # type: ignore[arg-type]
    except psycopg.OperationalError as error:
        return str(error).strip().splitlines()[0].split("failed: ", 1)[-1]
    return ""


def main() -> None:
    url = os.environ["ANTIBODY_DATABASE_URL"]
    with psycopg.connect(url) as connection:
        row = connection.execute(
            "SELECT version, cipher FROM pg_stat_ssl WHERE pid = pg_backend_pid()"
        ).fetchone()
    parts = urlsplit(url)
    elsewhere = url.replace(f"@{parts.hostname}", "@database.example")
    with tempfile.TemporaryDirectory() as folder:
        other = f"{folder}/other.pem"
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
             "-nodes", "-keyout", f"{folder}/key", "-out", other, "-subj", "/CN=other"],
            check=True, capture_output=True,
        )  # fmt: skip
        result = {
            "protocol": row[0] if row else None,
            "cipher": row[1] if row else None,
            "refused": {
                "without encryption": refused(url, sslmode="disable"),
                "server with another name": refused(elsewhere, hostaddr=parts.hostname or ""),
                "server of another authority": refused(url, sslrootcert=other),
            },
        }
    print(json.dumps(result, indent=1))
    if not result["protocol"] or not all(result["refused"].values()):  # type: ignore[attr-defined]
        raise SystemExit("a connection that had to fail was accepted")
    (ROOT / "evidence/database-connection.json").write_text(json.dumps(result, indent=1) + "\n")


main()
