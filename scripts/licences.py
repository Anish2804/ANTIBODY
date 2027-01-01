"""Fail if an installed Python package or a locked web package has a licence nobody has approved.

The approved list mirrors docs/dependencies.md. A new licence is a decision: read it, then add it in both places.
"""

from __future__ import annotations

import json
import re
import sys
from importlib import metadata
from pathlib import Path

APPROVED = {
    "MIT", "MIT-0", "0BSD", "BSD", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0", "ISC", "Zlib", "PSF-2.0",
    "CC0-1.0", "BSL-1.0", "CNRI-Python", "MPL-2.0", "LGPL-3.0-only", "OFL-1.1",
    "Apache-2.0 WITH LLVM-exception",
}  # fmt: skip
# Spellings from before packages declared SPDX expressions.
OLDER = {
    "MIT License": "MIT", "BSD License": "BSD", "ISC License (ISCL)": "ISC",
    "Apache Software License": "Apache-2.0", "Apache2.0": "Apache-2.0", "Apache 2.0": "Apache-2.0",
    "Apache 2.0 License": "Apache-2.0", "Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
}  # fmt: skip
PREFIX = "License :: OSI Approved :: "


def declared(package: metadata.Distribution) -> str:
    about = package.metadata
    if expression := about.get("License-Expression"):
        return expression
    kinds = [
        c.removeprefix(PREFIX) for c in about.get_all("Classifier") or [] if c.startswith(PREFIX)
    ]
    return " AND ".join(OLDER.get(k, k) for k in kinds) or OLDER.get(
        about.get("License") or "", about.get("License") or "none declared"
    )


def refused(expression: str) -> set[str]:
    """Every part must be approved, also of an OR: choosing a side is a decision as well."""
    parts = re.split(r" (?:AND|OR) ", expression.replace("(", "").replace(")", ""))
    return {part for part in parts if part not in APPROVED}


def main() -> int:
    found = {
        f"python {p.name}": declared(p) for p in metadata.distributions() if p.name != "antibody"
    }
    lock = json.loads((Path(__file__).parents[1] / "web/package-lock.json").read_text())
    found |= {
        f"web {path.rpartition('node_modules/')[2]}": entry.get("license", "none declared")
        for path, entry in lock["packages"].items()
        if path
    }
    wrong = {name: licence for name, licence in found.items() if refused(licence)}
    for name, licence in sorted(wrong.items()):
        print(f"{name}: {licence}")
    print(f"{len(found)} packages, {len(wrong)} with a licence that is not approved")
    return int(bool(wrong))


if __name__ == "__main__":
    sys.exit(main())
