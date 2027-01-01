"""Create the local certificate authority and the certificate of the database server.

The authority's key is deleted after use: whoever holds it could pose as the database. An expired or incomplete set is
replaced; then the database container has to be created again (`make up`).
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).parents[1]
FOLDER = (ROOT / os.environ.get("ANTIBODY_HOME", ".antibody")).resolve() / "certs"
NAMES = "subjectAltName=DNS:localhost,IP:127.0.0.1"
DAYS = "365"


def openssl(*command: str) -> None:
    subprocess.run(["openssl", *command], check=True, capture_output=True)


def usable() -> bool:
    """A month before the end it is renewed."""
    files = [FOLDER / n for n in ("ca.pem", "server.pem", "server.key")]
    return all(f.exists() for f in files) and not subprocess.run(
        ["openssl", "x509", "-in", str(files[1]), "-noout", "-checkend", str(30 * 86400)],
        capture_output=True, check=False,
    ).returncode  # fmt: skip


def main() -> None:
    if usable():
        print(f"certificates in {FOLDER} are valid")
        return
    FOLDER.mkdir(parents=True, exist_ok=True)
    FOLDER.chmod(0o700)
    curve = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes"]
    with tempfile.TemporaryDirectory() as private:
        key = f"{private}/ca.key"
        authority, server = str(FOLDER / "ca.pem"), str(FOLDER / "server.pem")
        openssl("req", "-x509", *curve, "-keyout", key, "-out", authority, "-days", DAYS,
                "-subj", "/CN=ANTIBODY local authority")  # fmt: skip
        openssl("req", "-x509", *curve, "-keyout", str(FOLDER / "server.key"), "-out", server,
                "-days", DAYS, "-subj", "/CN=localhost", "-addext", NAMES,
                "-addext", "basicConstraints=critical,CA:FALSE", "-CA", authority, "-CAkey", key)  # fmt: skip
    (FOLDER / "server.key").chmod(0o600)
    print(f"new certificates in {FOLDER}")


if __name__ == "__main__":
    main()
