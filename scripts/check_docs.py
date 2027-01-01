"""Check that documentation points at things that exist.

Covers relative links, `make` targets, and repository paths and test names written in backticks.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
PATHS = re.compile(r"`((?:src|docs|evidence|configs|scripts|bench|infra|tests|web)/[\w./-]+)`")


def built(path: str) -> bool:
    """Whether git ignores the path, as it does build output that a fresh checkout lacks."""
    command = ["git", "check-ignore", "-q", path.rstrip("/") + "/"]
    return subprocess.run(command, cwd=ROOT, check=False).returncode == 0


def main() -> None:
    tracked = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard", "*.md"], cwd=ROOT, capture_output=True,
        text=True, check=True,
    ).stdout.split()  # fmt: skip
    targets = set(
        re.findall(r"^([a-z][a-z-]*)(?=[ a-z-]*:)", (ROOT / "Makefile").read_text(), re.M)
    )
    names = re.search(r"^CHECKS := (.+)$", (ROOT / "Makefile").read_text(), re.M)
    targets |= set(names[1].split()) if names else set()
    tests = set(re.findall(r"^def (test_\w+)", "".join(
        p.read_text() for p in (ROOT / "tests").glob("*.py")), re.M))  # fmt: skip
    problems = []
    for name in tracked:
        file = ROOT / name
        if not file.exists():
            continue
        text = file.read_text()
        for link in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", text):
            outside = link.startswith(("http:", "https:", "mailto:"))
            if not outside and not (file.parent / link).exists():
                problems.append(f"{name}: broken link {link}")
        for call in re.findall(r"`make ([a-z- ]+)`|^make ([a-z- ]+)", text, re.M):
            for target in " ".join(call).split():
                if target not in targets:
                    problems.append(f"{name}: no make target {target}")
        for path in PATHS.findall(text):
            if not (ROOT / path).exists() and not built(path):
                problems.append(f"{name}: no file {path}")
        for test in re.findall(r"`(test_\w+)`", text):
            if test not in tests:
                problems.append(f"{name}: no test {test}")
    print("\n".join(problems) or f"{len(tracked)} documents consistent")
    sys.exit(bool(problems))


if __name__ == "__main__":
    main()
