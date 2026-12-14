"""Live smoke test (spends API quota): both embedding APIs, pgvector storage, and vector retrieval quality.

Run after seed_v2.py and embed.py.
"""
from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from db import DATA, connect
from embed import MODELS, embed, to_pg


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b)) / math.sqrt(sum(x * x for x in a) * sum(y * y for y in b))


def check(model: str, column: str, dims: int) -> None:
    # 1. API sanity check
    t0 = time.perf_counter()
    refund, refund2, lunch = embed([
        "Refunds must be netted in the reconciliation totals.",
        "The totals need to subtract refunded payments.",
        "Who wants to order lunch today?",
    ], model)
    latency_ms = (time.perf_counter() - t0) * 1000
    sim_para = cosine(refund, refund2)
    sim_chat = cosine(refund, lunch)
    assert sim_para > sim_chat + 0.1, f"paraphrase ({sim_para:.3f}) not closer than chatter ({sim_chat:.3f})"
    print(f"API OK ({model}, {dims}d | {latency_ms:.0f}ms | para={sim_para:.3f} vs chat={sim_chat:.3f})")

    # 2. Storage check
    with connect() as conn:
        missing, noisy = conn.execute(
            f"SELECT count(*) FILTER (WHERE NOT is_noise AND {column} IS NULL), "
            f"count(*) FILTER (WHERE is_noise AND {column} IS NOT NULL) FROM events"
        ).fetchone()
        assert missing == 0 and noisy == 0, f"missing={missing} noisy={noisy}"
        print("storage OK")

        # 3. Retrieval smoke check
        escalations = json.loads((DATA / "queries" / "escalations.json").read_text(encoding="utf-8"))
        truth = json.loads((DATA / "evaluation" / "ground_truth.json").read_text(encoding="utf-8"))

        total_must, hit_20, hit_40 = 0, 0, 0
        mrr_scores = []

        for esc in escalations:
            code = esc["project_code"]
            must = set(
                next(c for c in truth["cases"] if c["project_code"] == code)
                ["retrieval_expectations"]["must_retrieve_fixture_ids"]
            )
            texts = [esc["complaint_text"], *esc["client_vocabulary_variants"]]
            labels = ["complaint"] + [f"variant{i}" for i in range(1, len(texts))]

            for label, vector in zip(labels, embed(texts, model, query=True)):
                rows = conn.execute(
                    f"SELECT e.raw_payload->>'fixture_id', 1 - (e.{column} <=> %s::vector) AS sim "
                    "FROM events e JOIN projects p ON p.id = e.project_id "
                    "WHERE p.project_code = %s AND NOT e.is_noise ORDER BY sim DESC",
                    (to_pg(vector), code),
                ).fetchall()

                ranked_ids = [f for f, _ in rows]
                rr = next((1.0 / i for i, fid in enumerate(ranked_ids, 1) if fid in must), 0.0)
                mrr_scores.append(rr)
                total_must += len(must)
                hit_20 += len(must & set(ranked_ids[:20]))
                hit_40 += len(must & set(ranked_ids[:40]))

                print(
                    f"{code} {label:10s}: top20={len(must & set(ranked_ids[:20]))}/{len(must)}, "
                    f"top40={len(must & set(ranked_ids[:40]))}/{len(must)}, MRR={rr:.3f}"
                )

        print(
            f"\nSummary -> Recall@20: {hit_20}/{total_must} ({hit_20 / total_must:.1%}), "
            f"Recall@40: {hit_40}/{total_must} ({hit_40 / total_must:.1%}), "
            f"Mean MRR: {sum(mrr_scores) / len(mrr_scores):.4f}"
        )


def main() -> None:
    for model, (column, dims) in MODELS.items():
        check(model, column, dims)


if __name__ == "__main__":
    main()