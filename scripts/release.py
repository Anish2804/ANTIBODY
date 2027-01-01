"""Conditions and contents of a release. Used by .github/workflows/release.yml.

python scripts/release.py check v0.2.0          may this commit be released under this tag?
python scripts/release.py bundle v0.2.0 DIR     add manifest, notes and checksums to the files in DIR
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tarfile
import tomllib
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).parents[1]
# What staging ran. A later change to any of these needs a new staging drill.
STAGED = (
    "src",
    "web/src",
    "web/package-lock.json",
    "web/vite.config.ts",
    "pyproject.toml",
    "uv.lock",
    "configs",
)
# Nothing else may be published.
ALLOWED = ("antibody-*.whl", "antibody-*.tar.gz", "antibody-site-*.zip", "python.cdx.json",
           "web.cdx.json", "image-scan.json", "manifest.json", "notes.md", "SHA256SUMS")  # fmt: skip


def git(*command: str) -> str:
    return subprocess.run(["git", *command], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()  # fmt: skip


def version() -> str:
    found: str = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    return found


def notes(of: str) -> str:
    """The section of the changelog for this version."""
    text = (ROOT / "CHANGELOG.md").read_text()
    match = re.search(rf"^## {re.escape(of)}\b.*?\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return match[1].strip() if match else ""


def problems(tag: str) -> list[str]:
    found = []
    current = version()
    if tag != f"v{current}":
        found.append(f"the tag {tag} does not match the version {current}")
    if json.loads((ROOT / "web/package.json").read_text())["version"] != current:
        found.append("the web package has another version")
    if not notes(current):
        found.append(f"CHANGELOG.md has no section for {current}")
    if git("status", "--porcelain"):
        found.append("the checkout has changes")
    if subprocess.run(["git", "merge-base", "--is-ancestor", "HEAD", "origin/main"], cwd=ROOT,
                      check=False).returncode:  # fmt: skip
        found.append("the commit is not on main")
    staged = json.loads((ROOT / "evidence/staging.json").read_text())
    if len(staged["steps"]) != 4 or not all(s["passed"] for s in staged["steps"]):
        found.append("the staging drill is incomplete")
    if changed := git("diff", "--name-only", staged["candidate"], "HEAD", "--", *STAGED):
        found.append("changed since the staging drill: " + ", ".join(changed.splitlines()))
    return found


def untracked(archive: Path) -> list[str]:
    """Files of the source archive that git does not know: local notes, results or credentials."""
    known = set(git("ls-files").splitlines()) | {"PKG-INFO"}
    with tarfile.open(archive) as packed:
        names = [m.name.partition("/")[2] for m in packed.getmembers() if not m.isdir()]
    return [name for name in names if name not in known]


def bundle(tag: str, folder: Path) -> None:
    for archive in folder.glob("antibody-*.tar.gz"):
        if strangers := untracked(archive):
            raise SystemExit(f"{archive.name} holds untracked files: {', '.join(strangers[:10])}")
    (folder / "notes.md").write_text(notes(version()) + "\n")
    given = sorted(p for p in folder.iterdir() if p.name not in ("manifest.json", "SHA256SUMS"))
    digests = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in given}
    manifest = {
        "version": tag, "commit": git("rev-parse", "HEAD"),
        "evidence": hashlib.sha256((ROOT / "evidence/index.json").read_bytes()).hexdigest(),
        "files": {p.name: {"bytes": p.stat().st_size, "sha256": digests[p.name]} for p in given},
        "not_included": "Model weights and datasets are not part of a release; README.md says where they come from.",
    }  # fmt: skip
    target = folder / "manifest.json"
    target.write_text(json.dumps(manifest, indent=1) + "\n")
    digests[target.name] = hashlib.sha256(target.read_bytes()).hexdigest()
    (folder / "SHA256SUMS").write_text("".join(f"{d}  {n}\n" for n, d in sorted(digests.items())))
    if extra := [p.name for p in folder.iterdir() if not any(fnmatch(p.name, a) for a in ALLOWED)]:
        raise SystemExit(f"not on the list of public files: {', '.join(extra)}")
    print(f"{len(digests)} files, {sum(p.stat().st_size for p in folder.iterdir()) // 1024} KiB")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("check").add_argument("tag")
    making = commands.add_parser("bundle")
    making.add_argument("tag")
    making.add_argument("folder", type=Path)
    args = parser.parse_args()
    if args.action == "bundle":
        bundle(args.tag, args.folder)
        return 0
    found = problems(args.tag)
    print("\n".join(found) or f"{args.tag} may be released")
    return int(bool(found))


if __name__ == "__main__":
    sys.exit(main())
