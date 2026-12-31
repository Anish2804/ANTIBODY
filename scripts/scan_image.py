"""Known vulnerabilities in the operating system packages of the application image.

Asks OSV about each Debian source package and version. Python and JavaScript packages are covered
by `make security`. Exits non-zero when a fixed version exists that the image does not have.
"""

from __future__ import annotations

import json
import subprocess
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

IMAGE = "antibody:local"
OUT = Path(__file__).parents[1] / "evidence/image-scan.json"


def ask(path: str, body: Any = None) -> Any:
    request = urllib.request.Request(
        f"https://api.osv.dev/v1/{path}", None if body is None else json.dumps(body).encode()
    )
    with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
        return json.load(response)


def in_image(*command: str) -> str:
    return subprocess.run(
        ["docker", "run", "--rm", "--network", "none", "--entrypoint", command[0], IMAGE,
         *command[1:]], check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip


def newer(first: str, second: str) -> bool:
    """Debian's own ordering, from the image's dpkg."""
    done = subprocess.run(
        ["docker", "run", "--rm", "--network", "none", "--entrypoint", "dpkg", IMAGE,
         "--compare-versions", first, "gt", second], check=False,
    )  # fmt: skip
    return done.returncode == 0


def main() -> int:
    release = dict(
        line.split("=", 1) for line in in_image("cat", "/etc/os-release").splitlines() if line
    )["VERSION_ID"].strip('"')
    listed = in_image("dpkg-query", "-W", "-f", "${source:Package} ${source:Version}\n")
    packages = sorted({tuple(line.split()) for line in listed.splitlines()})
    ecosystem = f"Debian:{release}"
    answers = ask("querybatch", {"queries": [
        {"package": {"name": n, "ecosystem": ecosystem}, "version": v} for n, v in packages
    ]})["results"]  # fmt: skip
    identifiers = {r["id"] for answer in answers for r in answer.get("vulns", [])}
    with ThreadPoolExecutor(12) as pool:
        details = dict(zip(identifiers, pool.map(lambda i: ask(f"vulns/{i}"), identifiers),
                           strict=True))  # fmt: skip
    found = []
    for (name, version), answer in zip(packages, answers, strict=True):
        for reference in answer.get("vulns", []):
            detail = details[reference["id"]]
            fixes = [
                event["fixed"]
                for affected in detail.get("affected", [])
                if affected["package"] == {**affected["package"], "name": name,
                                           "ecosystem": ecosystem}
                for span in affected.get("ranges", [])
                for event in span["events"] if "fixed" in event
            ]  # fmt: skip
            found.append({
                "package": name, "version": version, "id": reference["id"],
                "fixed_in": fixes[0] if fixes else None,
                "actionable": any(newer(f, version) for f in fixes),
            })  # fmt: skip
    digest = subprocess.run(
        ["docker", "image", "inspect", IMAGE, "--format", "{{.Id}}"], check=True,
        capture_output=True, text=True,
    ).stdout.strip()  # fmt: skip
    actionable = [f for f in found if f["actionable"]]
    OUT.write_text(json.dumps({
        "image": digest, "system": ecosystem, "packages": len(packages), "advisories": len(found),
        "actionable": len(actionable), "found": found,
    }, indent=1) + "\n")  # fmt: skip
    print(f"{len(packages)} packages, {len(found)} advisories, {len(actionable)} with a fix")
    for item in actionable:
        print(f"  {item['package']} {item['version']}: {item['id']}, fixed in {item['fixed_in']}")
    return int(bool(actionable))


if __name__ == "__main__":
    sys.exit(main())
