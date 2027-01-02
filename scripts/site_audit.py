"""Compare the published site with the package that the workflow built, and look for private content in it.

gh run download RUN -n github-pages -D .antibody/site-audit
python3 scripts/site_audit.py https://anish2804.github.io/ANTIBODY/ .antibody/site-audit/artifact.tar

The package is read without unpacking it. Exit code 1 means that a file differs or that something has to be looked at.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import re
import subprocess
import tarfile
import urllib.error
import urllib.request
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

OUT = Path(__file__).parents[1] / "evidence/site-audit.json"
TEXT = {".js", ".css", ".html", ".json", ".txt", ".svg"}
# Addresses in licence texts belong to their authors. Questions and messages are two public datasets under CC BY 4.0.
THIRD_PARTY = {"LICENSE.txt", "THIRD-PARTY-LICENSES.txt", "ONNXRUNTIME-THIRD-PARTY.txt", "lab/sms.json", "lab/banking.json"}  # fmt: skip
NOTICES = ("LICENSE.txt", "THIRD-PARTY-LICENSES.txt", "ONNXRUNTIME-THIRD-PARTY.txt")
NOT_SERVED = (".git/HEAD", ".env", "STATUS.md", "src/main.tsx", "assets/index.js.map")
PRIVATE = {
    "mail address": r"[\w.+-]+@[\w-]+\.(?:com|org|net|in|io)\b",
    # The WebAssembly runtime names a user of its own virtual file system.
    "home folder": r"/home/(?!web_user)\w+|/Users/\w+|C:\\\\Users",
    "private key": r"BEGIN [A-Z ]*PRIVATE KEY",
    "access token": r"\b(?:gh[pousr]_\w{20,}|github_pat_\w{20,}|hf_\w{20,}|KGAT_\w{20,}|AKIA[0-9A-Z]{16})",
    "database address": r"postgres(?:ql)?://",
    "private network": r"\b(?:10\.\d+|192\.168)\.\d+\.\d+\b",
}


def served(address: str) -> tuple[int, str]:
    """Status and digest of what the host sends."""
    digest = hashlib.sha256()
    try:
        with urllib.request.urlopen(address, timeout=120) as answer:  # noqa: S310
            while block := answer.read(1 << 20):
                digest.update(block)
            return answer.status, digest.hexdigest()
    except urllib.error.HTTPError as error:
        return error.code, ""


def personal() -> list[str]:
    """Names of this machine and its owner. They are searched for and never written down."""
    mail = subprocess.run(
        ["git", "config", "user.email"], capture_output=True, text=True
    ).stdout.strip()
    return [
        v
        for v in (mail, f"/{getpass.getuser()}/", Path(__file__).parents[2].name + "/")
        if len(v) > 4
    ]


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("site")
    parser.add_argument("package", type=Path)
    given = parser.parse_args()
    if not given.site.startswith("https://"):
        raise SystemExit("the address of a published site starts with https://")
    site = given.site.rstrip("/") + "/"
    own, differs, found, hosts = personal(), [], [], Counter[str]()
    names, size = [], 0
    with tarfile.open(given.package) as package:
        for member in package:
            if not member.isfile():
                continue
            name = member.name.removeprefix("./")
            handle = package.extractfile(member)
            assert handle is not None
            content = handle.read()
            names.append(name)
            size += len(content)
            if served(site + name) != (200, hashlib.sha256(content).hexdigest()):
                differs.append(name)
            if Path(name).suffix not in TEXT:
                continue
            text = content.decode()
            found += [
                {"file": name, "what": "a name of the owner's machine"} for v in own if v in text
            ]
            if name not in THIRD_PARTY:
                found += [{"file": name, "what": what, "times": n}
                          for what, pattern in PRIVATE.items() if (n := len(re.findall(pattern, text)))]  # fmt: skip
                hosts.update(re.findall(r"https?://([\w.-]+)", text))
    exposed = [path for path in NOT_SERVED if served(site + path)[0] != 404]
    result: dict[str, Any] = {
        "site": site, "checked": datetime.now(UTC).isoformat(timespec="seconds"),
        "files": len(names), "bytes": size, "differ_from_the_package": differs,
        "private_content": found, "served_but_should_not_be": exposed,
        "missing_notices": [n for n in NOTICES if n not in names],
        "hosts_named_in_the_code": dict(sorted(hosts.items())),
    }  # fmt: skip
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))
    if differs or found or exposed or result["missing_notices"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
