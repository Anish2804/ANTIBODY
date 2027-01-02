"""How much a shortlist loses, and what the lexical query should contain.

Uses the complete gradient scores stored by the repair experiment, so every shortlist can be compared with an
exhaustive ranking. Planted labels are read only to score the results, in two ways: a record is relevant to a question if its
fault explains the wrong field, and it is wrong if it has any planted fault.

    uv run python -m bench.shortlist
"""

from __future__ import annotations

import json
import time
from itertools import combinations
from pathlib import Path
from typing import Any

import numpy as np

from antibody.data.build import read_jsonl
from antibody.ml import attribution, retrieval
from antibody.ml.experiment import encoder_dir, relevant_records

ROOT = Path(__file__).parents[1]
HOME = ROOT / ".antibody"
SEEDS = range(4)
BUDGETS = (20, 100, 500)
REVIEWED = (1, 5, 10, 20)
STORED = np.float32


def top_share(ranking: Any, relevant: set[int], k: int) -> float:
    """Share of the first ``k`` records that are relevant; a record missing from a shortlist counts."""
    return len(relevant.intersection(ranking[:k].tolist())) / k


def summary(rows: list[dict[str, float]]) -> dict[str, float]:
    return {key: round(float(np.mean([r[key] for r in rows])), 4) for key in rows[0]}


def harm(seed: int) -> tuple[Any, list[Any]]:
    with np.load(HOME / f"experiment/seed-{seed}/faulty/attribution.npz", allow_pickle=False) as s:
        weights = [float(w) for w in s["weights"]]
        scores = [
            attribution.CheckpointScores(
                s[f"dots_{i}"], s[f"record_norms_{i}"], s[f"query_norms_{i}"]
            )
            for i in range(len(weights))
        ]
    return attribution.combine(scores, weights).T, [
        attribution.combine([item], [1.0]).T for item in scores
    ]


def main() -> None:
    records = read_jsonl(HOME / "data/train_faulty.jsonl")
    ids = [r.example_id for r in records]
    place = {name: i for i, name in enumerate(ids)}
    planted = json.loads((HOME / "private/faults.json").read_text())
    wrong = {i for i, name in enumerate(ids) if name in planted}
    questions = {r.example_id: r for r in read_jsonl(HOME / "data/discovery.jsonl")}
    documents = [f"{r.prompt} {r.answer}" for r in records]
    lexical = retrieval.Bm25(documents)
    encoder = retrieval.Encoder(encoder_dir())
    started = time.perf_counter()
    vectors = encoder.encode(documents)
    encoding = time.perf_counter() - started

    queries: dict[str, list[dict[str, float]]] = {
        "question": [],
        "with_correction": [],
        "with_wrong_answer": [],
    }
    shortlists: dict[int, list[dict[str, float]]] = {budget: [] for budget in BUDGETS}
    exhaustive: list[dict[str, float]] = []
    chance: list[dict[str, float]] = []
    plain: list[dict[str, float]] = []
    clean_hits: list[dict[str, float]] = []
    absent = {budget: 0 for budget in BUDGETS}
    checkpoints: list[dict[str, float]] = []
    top: dict[int, dict[str, Any]] = {}
    search = 0.0
    for seed in SEEDS:
        folder = HOME / f"experiment/seed-{seed}"
        chosen = json.loads((folder / "selection.json").read_text())["incidents"]
        cases = json.loads((folder / "faulty/discovery.json").read_text())["cases"]
        incidents = [questions[i] for i in chosen]
        relevant = relevant_records(incidents, cases, records, planted)
        scores, by_checkpoint = harm(seed)
        top[seed] = {}
        for q, (incident, names) in enumerate(zip(incidents, relevant, strict=True)):
            wanted = {place[n] for n in names}
            full = retrieval.stable_rank(scores[q], ids)
            top[seed][incident.example_id] = full
            texts = {
                "question": incident.prompt,
                "with_correction": f"{incident.prompt} {incident.answer}",
                "with_wrong_answer": f"{incident.prompt} {cases[incident.example_id]['raw']}",
            }
            ranks = {
                name: retrieval.stable_rank(lexical.scores(t), ids) for name, t in texts.items()
            }
            started = time.perf_counter()
            meaning = vectors @ encoder.encode([texts["with_correction"]])[0]
            dense = retrieval.stable_rank(meaning, ids)
            search += time.perf_counter() - started
            keyword = ranks["with_correction"]
            fused = retrieval.stable_rank(retrieval.reciprocal_rank_fusion([keyword, dense]), ids)
            if not wanted:
                # Whatever is put first here accuses a record without a planted fault of this kind.
                clean_hits.append({
                    "records_above_zero_harm": float(np.mean(scores[q] > 0)),
                    "top_20_with_another_fault": top_share(full, wrong, 20),
                })  # fmt: skip
                continue
            for name, rank in ranks.items():
                queries[name].append(
                    {f"precision_at_{k}": top_share(rank, wanted, k) for k in REVIEWED}
                )
            chance.append({"relevant": len(wanted) / len(ids), "wrong": len(wrong) / len(ids)})
            plain.append(
                {
                    "bm25_wrong_at_20": top_share(keyword, wrong, 20),
                    "dense_wrong_at_20": top_share(dense, wrong, 20),
                }
            )
            exhaustive.append({
                **{f"precision_at_{k}": top_share(full, wanted, k) for k in REVIEWED},
                "wrong_at_20": top_share(full, wrong, 20),
                "first_relevant_rank": 1 + next(i for i, r in enumerate(full.tolist()) if r in wanted),
            })  # fmt: skip
            one = by_checkpoint[int(np.argmax([np.abs(c[q]).sum() for c in by_checkpoint]))][q]
            checkpoints.append({
                "strongest_checkpoint_top_20_shared": len(
                    set(retrieval.stable_rank(one, ids)[:20].tolist()) & set(full[:20].tolist())) / 20,
            })  # fmt: skip
            for budget in BUDGETS:
                pools = {
                    "bm25": keyword[:budget],
                    "dense": dense[:budget],
                    "fusion": fused[:budget],
                }
                row: dict[str, float] = {}
                for name, pool in pools.items():
                    inside = set(pool.tolist())
                    kept = np.array([i for i in full.tolist() if i in inside])
                    row[f"{name}_relevant_found"] = len(wanted & inside) / len(wanted)
                    row[f"{name}_then_gradient_precision_at_10"] = top_share(kept, wanted, 10)
                    row[f"{name}_then_gradient_wrong_at_20"] = top_share(kept, wrong, 20)
                absent[budget] += int(full[0]) not in set(pools["fusion"].tolist())
                shortlists[budget].append(row)
    shared = []
    for first, second in combinations(SEEDS, 2):
        for name in top[first].keys() & top[second].keys():
            a, b = top[first][name], top[second][name]
            shared.append({
                "top_20_shared": len(set(a[:20].tolist()) & set(b[:20].tolist())) / 20,
                "rank_correlation": float(np.corrcoef(np.argsort(a), np.argsort(b))[0, 1]),
            })  # fmt: skip
    result = {
        "records": len(records), "questions_with_planted_cause": len(exhaustive),
        "questions_without_planted_cause": len(clean_hits),
        "share_of_all_records": summary(chance),
        "keyword_and_embedding": summary(plain),
        "lexical_query": {name: summary(rows) for name, rows in queries.items()},
        "exhaustive_gradient": summary(exhaustive),
        "shortlist": {
            str(b): {**summary(rows), "strongest_suspect_absent": round(absent[b] / len(rows), 4)}
            for b, rows in shortlists.items()
        },
        "without_planted_cause": summary(clean_hits),
        "checkpoints": summary(checkpoints),
        "between_seeds": {"pairs": len(shared), **summary(shared)},
        "vectors": {
            "dimensions": vectors.shape[1],
            "estimated_bytes": len(records) * vectors.shape[1] * np.dtype(STORED).itemsize,
            "measured_bytes": int(vectors.astype(STORED).nbytes),
            "encode_all_seconds": round(encoding, 2),
            "encode_query_and_search_ms": round(1000 * search / (len(exhaustive) + len(clean_hits)), 2),
        },
    }  # fmt: skip
    (ROOT / "evidence/shortlist.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
