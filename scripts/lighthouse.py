"""Measure a running copy of the public site with Lighthouse and fail below the floor of any category.

python scripts/lighthouse.py http://localhost:5303/demo/

Runs follow each other, because two at once would slow each other down. Scores are medians. The phone profile slows the
processor four times and simulates a slow mobile network.
"""

from __future__ import annotations

import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parents[1]
OUT = ROOT / "evidence/lighthouse.json"
VERSION = "13.9.1"
PAGES = {"start": ("", 3), "live": ("#/live", 1), "models": ("#/models", 1)}
FLOORS = {"performance": 0.9, "accessibility": 1.0, "best-practices": 1.0, "seo": 1.0}
TIMES = ("first-contentful-paint", "largest-contentful-paint", "total-blocking-time",
         "cumulative-layout-shift")  # fmt: skip


def chromium() -> str:
    ask = "console.log(require('@playwright/test').chromium.executablePath())"
    return subprocess.run(["node", "-e", ask], cwd=ROOT / "web", check=True, capture_output=True,
                          text=True).stdout.strip()  # fmt: skip


def measure(url: str, form: str, browser: str) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as folder:
        report = Path(folder) / "report.json"
        command = [
            "npx", "-y", f"lighthouse@{VERSION}", url, "--quiet", "--no-enable-error-reporting",
            "--chrome-flags=--headless=new --no-sandbox", "--output=json", f"--output-path={report}",
        ]  # fmt: skip
        if form == "desktop":
            command.append("--preset=desktop")
        done = subprocess.run(command, env=os.environ | {"CHROME_PATH": browser}, check=False,
                              capture_output=True, text=True)  # fmt: skip
        if done.returncode:
            raise SystemExit(done.stderr[-1500:])
        found: dict[str, Any] = json.loads(report.read_text())
    return found


def main() -> int:
    site = sys.argv[1].rstrip("/") + "/"
    browser = chromium()
    results, failed = [], []
    for page, (route, times) in PAGES.items():
        for form in ("phone", "desktop"):
            runs = [measure(site + route, form, browser) for _ in range(times)]
            scores = {
                name: statistics.median(r["categories"][name]["score"] for r in runs)
                for name in FLOORS
            }
            figures = {
                name: round(statistics.median(r["audits"][name]["numericValue"] for r in runs), 3)
                for name in TIMES
            }
            weak = sorted({
                key for r in runs for category in r["categories"].values()
                for ref in category["auditRefs"] if ref["weight"]
                for key in [ref["id"]] if (r["audits"][key]["score"] or 0) < 0.9
                and r["audits"][key]["scoreDisplayMode"] not in ("notApplicable", "manual", "informative")
            })  # fmt: skip
            results.append({"page": page, "form": form, "runs": times, "scores": scores,
                            "figures": figures, "weak": weak})  # fmt: skip
            failed += [f"{page} {form} {n}: {s}" for n, s in scores.items() if s < FLOORS[n]]
            print(page, form, scores, weak, flush=True)
    OUT.write_text(json.dumps({
        "finished": datetime.now(UTC).isoformat(timespec="seconds"), "lighthouse": VERSION,
        "site": "local production build" if "localhost" in site else site,
        "machine": f"{platform.machine()}, {os.cpu_count()} threads", "floors": FLOORS,
        "results": results, "failed": failed,
    }, indent=1) + "\n")  # fmt: skip
    print("\n".join(failed) or "every score is at or above its floor")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
