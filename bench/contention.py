"""Reviewers who decide on one patch at the same moment, and questions that fill the context.

python -m bench.contention approvals     uses a disposable database
python -m bench.contention context       loads the base model; generation is cut at 24 tokens

Each writes its own part of evidence/contention.json.
"""

from __future__ import annotations

import argparse
import json
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import psycopg
import torch
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row

from antibody.domain.access import Principal
from antibody.ml import lm
from antibody.services import errors, patches, releases
from antibody.store.db import Database, database_url, migrate
from bench.capacity import CASES, fill

OUT = Path(__file__).parents[1] / "evidence/contention.json"
NAME, TENANT = "antibody_bench_contention", "race"
TOGETHER, ROUNDS = (1, 2, 4, 8), 12
LENGTHS, REPEATS, NEW_TOKENS = (32, 64, 128, 256, 480), 7, 24


def race(db: Database, patch: dict[str, Any], count: int, round_: int) -> tuple[list[float], int]:
    """Every reviewer decides at the same moment; exactly one decision may stand."""
    gate = threading.Barrier(count)

    def decide(i: int) -> tuple[float, bool]:
        who = Principal(f"r{count}-{round_}-{i}", TENANT, frozenset({"patch_reviewer"}))
        gate.wait(10)
        began = time.perf_counter()
        try:
            with db.tx() as tx:
                patches.review(tx, who, patch["patch_id"], patch["digest"],
                               ("APPROVE", "REJECT")[i % 2], "read")  # fmt: skip
            won = True
        except errors.Conflict:
            won = False
        return (time.perf_counter() - began) * 1000, won

    with ThreadPoolExecutor(count) as pool:
        found = list(pool.map(decide, range(count)))
    return [ms for ms, _ in found], sum(won for _, won in found)


def approvals() -> dict[str, Any]:
    owner_url = database_url()
    url = make_conninfo(owner_url, dbname=NAME)
    if len(TOGETHER) * ROUNDS > CASES:
        raise ValueError("not enough cases")
    with psycopg.connect(owner_url, autocommit=True) as admin:
        drop = sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(NAME))
        admin.execute(drop)
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(NAME)))
        try:
            with psycopg.connect(url, row_factory=dict_row) as owner:
                migrate(owner)
                owner.execute("INSERT INTO tenants (tenant_id) VALUES (%s)", (TENANT,))
                fill(owner, TENANT)
                row = owner.execute("SELECT bundle_digest FROM runs LIMIT 1").fetchone()
                assert row is not None
                releases.initialize(owner, TENANT, row["bundle_digest"])
                owner.execute("UPDATE incidents SET status = 'DIAGNOSED'")
            db = Database(url, size=8)
            author = Principal("author", TENANT, frozenset({"ml_operator"}))
            runs = []
            case = 0
            for count in TOGETHER:
                taken: list[float] = []
                standing = []
                for round_ in range(ROUNDS):
                    with db.tx() as tx:
                        patch = patches.propose_configuration_patch(
                            tx, author, f"inc_{case}", row["bundle_digest"], {"tool": "deadline_v1"}
                        )
                    case += 1
                    ms, won = race(db, patch, count, round_)
                    taken += ms
                    standing.append(won)
                runs.append({
                    "reviewers": count, "patches": ROUNDS, "decisions_that_stand": sorted(set(standing)),
                    "median_ms": round(statistics.median(taken), 1), "slowest_ms": round(max(taken), 1),
                })  # fmt: skip
            db.close()
        finally:
            admin.execute(drop)
    return {"runs": runs}


def context() -> dict[str, Any]:
    torch.set_num_threads(4)
    tokenizer = lm.load_tokenizer(lm.base_model_dir())
    model = lm.load_base(lm.base_model_dir(), verify=False).eval()
    passage = "[KB-1@2] Kettle orders: return within 10 working days. Opened packs are excluded.\n"
    ids = tokenizer(passage * 40, add_special_tokens=False).input_ids
    runs = []
    for length in LENGTHS:
        inputs = torch.tensor([ids[:length]])
        first: list[float] = []
        whole: list[float] = []
        for repeat in range(REPEATS + 1):
            for tokens, kept in ((1, first), (NEW_TOKENS, whole)):
                began = time.perf_counter()
                model.generate(
                    input_ids=inputs, attention_mask=torch.ones_like(inputs), do_sample=False,
                    min_new_tokens=tokens, max_new_tokens=tokens, pad_token_id=tokenizer.pad_token_id,
                )  # fmt: skip
                if repeat:  # the first pass warms up
                    kept.append((time.perf_counter() - began) * 1000)
        one, all_ = statistics.median(first), statistics.median(whole)
        runs.append({
            "prompt_tokens": length, "first_token_ms": round(one), "answer_ms": round(all_),
            "ms_per_further_token": round((all_ - one) / (NEW_TOKENS - 1), 1),
        })  # fmt: skip
    return {"new_tokens": NEW_TOKENS, "threads": 4, "limit": lm.MAX_TOKENS, "runs": runs}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part", choices=("approvals", "context"))
    name = parser.parse_args().part
    found = {"approvals": approvals, "context": context}[name]()
    kept = json.loads(OUT.read_text()) if OUT.exists() else {}
    OUT.write_text(json.dumps({**kept, name: found}, indent=1) + "\n")
    print(json.dumps(found, indent=1))


if __name__ == "__main__":
    main()
