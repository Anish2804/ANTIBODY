"""How long until an open operator console shows an answer that somebody has just reported?

Reports come one at a time with a quiet time between them. Under steady changes the console waits up to three
seconds between two reloads (`web/src/pace.ts`), which this does not measure. Needs what `console_cost.py` needs.
"""

from __future__ import annotations

import json
import os
import random
import secrets
import time
from pathlib import Path

import httpx
import psycopg
from console_cost import console
from load import HOME, RUN, percentiles
from psycopg.rows import dict_row
from steady import BASE, start, stop

from antibody.seed import seed

OUT = Path(__file__).parents[1] / "evidence/console-delay.json"
REPORTS = 200  # the fewest that support a 95th percentile
QUIET = (3.1, 3.6)  # seconds between two reports, longer than the pause of the console
TARGET_MS = 250


def main() -> None:
    url, tenant = os.environ["ANTIBODY_DATABASE_URL"], f"delay-{secrets.token_hex(4)}"
    with psycopg.connect(url, row_factory=dict_row) as owner:
        passwords = seed(owner, HOME, 0, tenant)
    load = os.getloadavg()[0]
    process, _ = start(cold=False)
    answered: list[float] = []
    try:
        with httpx.Client(base_url=BASE, timeout=60) as client:
            body = {
                "tenant": tenant,
                "login": f"reporter@{tenant}",
                "password": passwords["reporter"],
            }
            token = client.post("/v1/session", json=body).raise_for_status().json()["csrf_token"]
            client.headers["X-CSRF-Token"] = token

            def send(path: str, payload: dict[str, object]) -> dict[str, str]:
                key = {"Idempotency-Key": secrets.token_hex(12)}
                found: dict[str, str] = (
                    client.post(path, json=payload, headers=key).raise_for_status().json()
                )
                return found

            runs = [send("/v1/runs", RUN)["run_id"] for _ in range(REPORTS + 1)]
            send("/v1/feedback", {"run_id": runs.pop(), "reason": "WRONG_DEADLINE"})
            browser = console("console with events", tenant, passwords["auditor"])
            assert browser is not None
            time.sleep(4)
            for run in runs:
                send("/v1/feedback", {"run_id": run, "reason": "WRONG_DEADLINE"})
                answered.append(time.time() * 1000)
                time.sleep(random.uniform(*QUIET))
            out, _ = browser.communicate("done\n", timeout=30)
    finally:
        stop(process)
    paints = json.loads(out)["paints"]
    if len(paints) != REPORTS:
        raise SystemExit(f"{len(paints)} of {REPORTS} reports were seen on the page")
    arrival = percentiles([painted - arrived for arrived, painted in paints])
    whole = percentiles(
        [painted - sent for (_, painted), sent in zip(paints, answered, strict=True)]
    )
    result = {
        "reports": REPORTS, "seconds_between": QUIET, "load_average_before": round(load, 2),
        "event_arrival_to_paint": arrival, "report_accepted_to_paint": whole,
        "target_p95_ms": TARGET_MS, "met": arrival["p95_ms"] <= TARGET_MS,
    }  # fmt: skip
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
