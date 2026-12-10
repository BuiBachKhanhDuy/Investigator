"""Side-by-side retrieval evaluation comparing:
1. gemini-embedding-2 (1536d)
2. qwen3-embedding:4b (2560d)
3. Weighted Hybrid (alpha * Dense + (1 - alpha) * BM25, default alpha=0.85)
4. Optional Top-40 Reranker via Ollama (--rerank-model <model>)

Usage:
    python evaluate_embeddings.py
    python evaluate_embeddings.py --alpha 0.90
    python evaluate_embeddings.py --rerank-model qwen3:4b
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import time
from collections import Counter
from pathlib import Path

import requests

from db import DATA, connect
from embed import (
    BATCH as GEMINI_BATCH,
    DIMS as GEMINI_DIMS,
    MODEL as GEMINI_MODEL,
    client as gemini_client,
    embed as gemini_embed,
    event_text,
    query as gemini_query,
)

OLLAMA_MODEL = "qwen3-embedding:4b"
OLLAMA_DIMS = 2560
OLLAMA_EMBED_URL = "http://localhost:11434/api/embed"
OLLAMA_GENERATE_URL = "http://localhost:11434/api/generate"
OLLAMA_BATCH = 32
DEFAULT_CACHE_DIR = Path(".eval_cache")
TOKEN_RE = re.compile(r"[a-z0-9_]+")


def ollama_query(text: str) -> str:
    return f"Instruct: Given an investigation query, retrieve relevant event logs and messages\nQuery: {text}"


def ollama_embed(texts: list[str], dims: int = OLLAMA_DIMS) -> list[list[float]]:
    resp = requests.post(
        OLLAMA_EMBED_URL,
        json={"model": OLLAMA_MODEL, "input": texts, "dimensions": dims, "keep_alive": -1},
        timeout=300,
    )
    resp.raise_for_status()
    vectors = resp.json()["embeddings"]
    assert len(vectors) == len(texts), f"sent {len(texts)} texts, got {len(vectors)} vectors"
    assert all(len(v) == dims for v in vectors), f"expected {dims} dims, got {len(vectors[0])}"
    return vectors


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


class BM25Index:
    """Lightweight Okapi BM25 index per project (zero external dependencies)."""

    def __init__(self, docs: list[tuple[str, str]], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self.doc_ids = [fid for fid, _ in docs]
        self.tfs: list[Counter[str]] = []
        self.doc_lens: list[int] = []
        df: Counter[str] = Counter()

        for _, text in docs:
            tokens = self.tokenize(text)
            tf = Counter(tokens)
            self.tfs.append(tf)
            self.doc_lens.append(len(tokens))
            df.update(tf.keys())

        n_docs = len(docs)
        self.avgdl = (sum(self.doc_lens) / n_docs) if n_docs else 1.0
        self.idf = {
            term: math.log(1.0 + (n_docs - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

    @staticmethod
    def tokenize(text: str) -> list[str]:
        return TOKEN_RE.findall(text.lower())

    def score_all(self, query_text: str) -> list[tuple[str, float]]:
        q_tokens = self.tokenize(query_text)
        scores: list[tuple[str, float]] = []
        for fid, tf, dl in zip(self.doc_ids, self.tfs, self.doc_lens):
            s = 0.0
            norm = 1.0 - self.b + self.b * (dl / self.avgdl)
            for term in q_tokens:
                freq = tf.get(term, 0)
                if freq == 0:
                    continue
                idf = self.idf.get(term, 0.0)
                s += idf * (freq * (self.k1 + 1.0)) / (freq + self.k1 * norm)
            scores.append((fid, s))
        scores.sort(key=lambda x: x[1], reverse=True)
        return scores


def batched_embed(texts: list[str], batch_size: int, fn) -> tuple[list[list[float]], float]:
    vectors: list[list[float]] = []
    t0 = time.perf_counter()
    for start in range(0, len(texts), batch_size):
        vectors.extend(fn(texts[start:start + batch_size]))
    elapsed_ms = (time.perf_counter() - t0) * 1000
    return vectors, elapsed_ms


def cache_key(model_name: str, texts: list[str]) -> str:
    h = hashlib.sha256(model_name.encode("utf-8"))
    for t in texts:
        h.update(b"\x00")
        h.update(t.encode("utf-8"))
    return h.hexdigest()[:16]


def load_or_compute_embeddings(
    model_key: str,
    model_name: str,
    texts: list[str],
    batch_size: int,
    embed_fn,
    cache_dir: Path | None,
) -> tuple[list[list[float]], float, bool]:
    if cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        path = cache_dir / f"{model_key}_{cache_key(model_name, texts)}.json"
        if path.exists():
            payload = json.loads(path.read_text(encoding="utf-8"))
            return payload["vectors"], payload["elapsed_ms"], True

    vectors, elapsed_ms = batched_embed(texts, batch_size, embed_fn)
    if cache_dir is not None:
        path = cache_dir / f"{model_key}_{cache_key(model_name, texts)}.json"
        path.write_text(
            json.dumps({"model": model_name, "elapsed_ms": elapsed_ms, "vectors": vectors}),
            encoding="utf-8",
        )
    return vectors, elapsed_ms, False


def sanity_check(name: str, embed_fn) -> dict:
    samples = [
        "Refunds must be netted in the reconciliation totals.",
        "The totals need to subtract refunded payments.",
        "Who wants to order lunch today?",
    ]
    t0 = time.perf_counter()
    refund, refund2, lunch = embed_fn(samples)
    latency_ms = (time.perf_counter() - t0) * 1000
    norm = math.sqrt(sum(x * x for x in refund))
    sim_para = cosine(refund, refund2)
    sim_chat = cosine(refund, lunch)
    margin = sim_para - sim_chat
    assert abs(norm - 1.0) < 0.01, f"{name}: vector not normalised (norm={norm:.4f})"
    assert margin > 0.1, f"{name}: paraphrase ({sim_para:.3f}) not > chatter ({sim_chat:.3f}) + 0.1"
    return {
        "latency_ms": round(latency_ms, 1),
        "norm": round(norm, 4),
        "sim_paraphrase": round(sim_para, 4),
        "sim_chatter": round(sim_chat, 4),
        "margin": round(margin, 4),
    }


def average_precision(ranked_ids: list[str], must: set[str]) -> float:
    if not must:
        return 0.0
    hits = 0
    precisions = []
    for rank, fid in enumerate(ranked_ids, 1):
        if fid in must:
            hits += 1
            precisions.append(hits / rank)
    return sum(precisions) / len(must)


def ndcg_at_k(ranked_ids: list[str], must: set[str], k: int = 20) -> float:
    dcg = sum(
        1.0 / math.log2(rank + 1)
        for rank, fid in enumerate(ranked_ids[:k], 1)
        if fid in must
    )
    ideal_hits = min(len(must), k)
    idcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1))
    return dcg / idcg if idcg > 0 else 0.0


def evaluate_ranking(scored: list[tuple[str, float]], must: set[str]) -> dict:
    ranked_ids = [fid for fid, _ in scored]
    rank_map = {fid: rank for rank, fid in enumerate(ranked_ids, 1)}

    rel_sims = [sim for fid, sim in scored if fid in must]
    nonrel_sims = [sim for fid, sim in scored if fid not in must]

    rr = next((1.0 / rank for rank, fid in enumerate(ranked_ids, 1) if fid in must), 0.0)
    top5 = set(ranked_ids[:5])
    top10 = set(ranked_ids[:10])
    top20 = set(ranked_ids[:20])
    top40 = set(ranked_ids[:40])

    return {
        "n_events": len(scored),
        "n_must": len(must),
        "hit_5": len(must & top5),
        "hit_10": len(must & top10),
        "hit_20": len(must & top20),
        "hit_40": len(must & top40),
        "recall_5": len(must & top5) / len(must) if must else 0.0,
        "recall_10": len(must & top10) / len(must) if must else 0.0,
        "recall_20": len(must & top20) / len(must) if must else 0.0,
        "recall_40": len(must & top40) / len(must) if must else 0.0,
        "mrr": rr,
        "ap": average_precision(ranked_ids, must),
        "ndcg_20": ndcg_at_k(ranked_ids, must, 20),
        "mean_rel_sim": sum(rel_sims) / len(rel_sims) if rel_sims else 0.0,
        "mean_nonrel_sim": sum(nonrel_sims) / len(nonrel_sims) if nonrel_sims else 0.0,
        "missed_top20": sorted(
            ((fid, rank_map.get(fid, -1)) for fid in (must - top20)),
            key=lambda x: x[1],
        ),
    }


def score_query(
    q_vec: list[float],
    project_events: list[tuple[str, list[float]]],
    must: set[str],
) -> tuple[dict, list[tuple[str, float]]]:
    scored = sorted(
        ((fid, cosine(q_vec, e_vec)) for fid, e_vec in project_events),
        key=lambda x: x[1],
        reverse=True,
    )
    return evaluate_ranking(scored, must), scored


def minmax_norm(scored: list[tuple[str, float]]) -> dict[str, float]:
    if not scored:
        return {}
    vals = [s for _, s in scored]
    lo, hi = min(vals), max(vals)
    span = hi - lo
    if span <= 1e-12:
        return {fid: 0.0 for fid, _ in scored}
    return {fid: (s - lo) / span for fid, s in scored}


def score_weighted_hybrid(
    dense_scored: list[tuple[str, float]],
    bm25_scored: list[tuple[str, float]],
    must: set[str],
    alpha: float = 0.85,
) -> dict:
    d_norm = minmax_norm(dense_scored)
    b_norm = minmax_norm(bm25_scored)
    fused = sorted(
        (
            (fid, alpha * d_norm[fid] + (1.0 - alpha) * b_norm.get(fid, 0.0))
            for fid in d_norm
        ),
        key=lambda x: x[1],
        reverse=True,
    )
    return evaluate_ranking(fused, must)


def rerank_top_k_ollama(
    model: str,
    query_text: str,
    candidates: list[tuple[str, float]],
    doc_lookup: dict[str, str],
    top_k: int = 40,
) -> list[tuple[str, float]]:
    """Pointwise LLM reranker over top_k candidates via Ollama /api/generate."""
    head = candidates[:top_k]
    tail = candidates[top_k:]
    reranked_head: list[tuple[str, float]] = []

    for idx, (fid, dense_score) in enumerate(head):
        doc_snippet = doc_lookup[fid][:1200]
        prompt = (
            "Rate how relevant the following event log is for investigating the user query.\n"
            "Reply with ONLY a single integer from 0 (irrelevant) to 10 (direct evidence/root cause).\n\n"
            f"Query: {query_text}\n\n"
            f"Event:\n{doc_snippet}\n\n"
            "Score (0-10):"
        )
        resp = requests.post(
            OLLAMA_GENERATE_URL,
            json={
                "model": model,
                "prompt": prompt,
                "stream": False,
                "options": {"temperature": 0, "num_predict": 8},
                "keep_alive": -1,
            },
            timeout=120,
        )
        resp.raise_for_status()
        raw = resp.json().get("response", "").strip()
        m = re.search(r"\b(10|[0-9])\b", raw)
        rel_score = float(m.group(1)) if m else 0.0
        # Combine integer relevance score with original dense score as tie-breaker
        reranked_head.append((fid, rel_score + dense_score * 0.01 - idx * 1e-5))

    reranked_head.sort(key=lambda x: x[1], reverse=True)
    min_head = reranked_head[-1][1] if reranked_head else 0.0
    shifted_tail = [(fid, min_head - 1.0 - i * 1e-4) for i, (fid, _) in enumerate(tail)]
    return reranked_head + shifted_tail


def aggregate_metrics(records: list[dict]) -> dict:
    total_must = sum(r["n_must"] for r in records)
    n = len(records)
    return {
        "queries": n,
        "total_must": total_must,
        "recall_5": sum(r["hit_5"] for r in records) / total_must if total_must else 0.0,
        "recall_10": sum(r["hit_10"] for r in records) / total_must if total_must else 0.0,
        "recall_20": sum(r["hit_20"] for r in records) / total_must if total_must else 0.0,
        "recall_40": sum(r["hit_40"] for r in records) / total_must if total_must else 0.0,
        "mrr": sum(r["mrr"] for r in records) / n,
        "map": sum(r["ap"] for r in records) / n,
        "ndcg_20": sum(r["ndcg_20"] for r in records) / n,
    }


def fetch_events() -> list[dict]:
    sql = (
        "SELECT p.project_code, e.raw_payload->>'fixture_id', "
        "coalesce(e.raw_payload->'source_raw'->>'subject', e.raw_payload->'source_raw'->>'title'), "
        "e.occurred_at, a.full_name, a.role, e.source_channel, e.event_type, e.tags, "
        "e.summary, par.summary, e.raw_content "
        "FROM events e "
        "JOIN projects p ON p.id = e.project_id "
        "LEFT JOIN actors a ON a.id = e.actor_id "
        "LEFT JOIN events par ON par.id = e.parent_event_id "
        "WHERE NOT e.is_noise "
        "ORDER BY p.project_code, e.occurred_at"
    )
    with connect() as conn:
        rows = conn.execute(sql).fetchall()
    return [
        {
            "project_code": r[0],
            "fixture_id": r[1],
            "text": event_text(*r[2:]),
        }
        for r in rows
    ]


def print_summary(
    gem_sanity: dict,
    oll_sanity: dict,
    gem_doc_ms: float,
    oll_doc_ms: float,
    gem_q_ms: float,
    oll_q_ms: float,
    gem_cached: bool,
    oll_cached: bool,
    per_query: list[dict],
    alpha: float,
    rerank_model: str | None,
) -> None:
    print("=" * 114)
    print("SANITY & LATENCY")
    print("=" * 114)
    for label, s, d_ms, q_ms, cached in [
        (f"{GEMINI_MODEL} ({GEMINI_DIMS}d)", gem_sanity, gem_doc_ms, gem_q_ms, gem_cached),
        (f"{OLLAMA_MODEL} ({OLLAMA_DIMS}d)", oll_sanity, oll_doc_ms, oll_q_ms, oll_cached),
    ]:
        tag = " [cached]" if cached else ""
        print(
            f"{label:28s} | sanity={s['latency_ms']:6.1f}ms | norm={s['norm']:.4f} | "
            f"para={s['sim_paraphrase']:.3f} vs chat={s['sim_chatter']:.3f} (margin=+{s['margin']:.3f}) | "
            f"docs={d_ms:.0f}ms{tag} | queries={q_ms:.0f}ms{tag}"
        )

    print("\n" + "=" * 114)
    print(f"PER-QUERY COMPARISON (Weighted Hybrid alpha={alpha:.2f})")
    print("=" * 114)
    rerank_hdr = f" | {'Rnk R@5':7s} {'R@20':6s} {'MRR':5s}" if rerank_model else ""
    header = (
        f"{'Project':8s} {'Query':9s} | "
        f"{'Gem R@5':7s} {'R@20':6s} {'MRR':5s} | "
        f"{'Oll R@5':7s} {'R@20':6s} {'MRR':5s} | "
        f"{'Hyb R@5':7s} {'R@20':6s} {'MRR':5s}"
        + rerank_hdr
    )
    print(header)
    print("-" * len(header))

    for row in per_query:
        g, o, h = row["gemini"], row["ollama"], row["hybrid"]
        line = (
            f"{row['project_code']:8s} {row['label']:9s} | "
            f"{g['hit_5']:2d}/{g['n_must']:<4d} {g['hit_20']:2d}/{g['n_must']:<3d} {g['mrr']:.3f} | "
            f"{o['hit_5']:2d}/{o['n_must']:<4d} {o['hit_20']:2d}/{o['n_must']:<3d} {o['mrr']:.3f} | "
            f"{h['hit_5']:2d}/{h['n_must']:<4d} {h['hit_20']:2d}/{h['n_must']:<3d} {h['mrr']:.3f}"
        )
        if rerank_model:
            rk = row["rerank"]
            line += f" | {rk['hit_5']:2d}/{rk['n_must']:<4d} {rk['hit_20']:2d}/{rk['n_must']:<3d} {rk['mrr']:.3f}"
        print(line)

    gem_agg = aggregate_metrics([r["gemini"] for r in per_query])
    oll_agg = aggregate_metrics([r["ollama"] for r in per_query])
    hyb_agg = aggregate_metrics([r["hybrid"] for r in per_query])
    rk_agg = aggregate_metrics([r["rerank"] for r in per_query]) if rerank_model else None

    print("\n" + "=" * 114)
    print("OVERALL SUMMARY")
    print("=" * 114)
    metrics = [
        ("Recall@5", "recall_5", "{:.1%}"),
        ("Recall@10", "recall_10", "{:.1%}"),
        ("Recall@20", "recall_20", "{:.1%}"),
        ("Recall@40 (ceiling)", "recall_40", "{:.1%}"),
        ("Mean MRR", "mrr", "{:.4f}"),
        ("MAP", "map", "{:.4f}"),
        ("nDCG@20", "ndcg_20", "{:.4f}"),
    ]
    rk_col = f" | {'Rerank@40':16s}" if rerank_model else ""
    print(f"{'Metric':20s} | {'Gemini (1536d)':16s} | {'Ollama (2560d)':16s} | {f'Hybrid ({alpha:.2f})':16s}{rk_col}")
    print("-" * (96 if rerank_model else 78))
    for title, key, fmt in metrics:
        gv, ov, hv = gem_agg[key], oll_agg[key], hyb_agg[key]
        rk_val = f" | {fmt.format(rk_agg[key]):16s}" if rk_agg else ""
        print(f"{title:20s} | {fmt.format(gv):16s} | {fmt.format(ov):16s} | {fmt.format(hv):16s}{rk_val}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare Gemini vs Ollama vs Weighted Hybrid & Top-40 Reranker.")
    parser.add_argument("--no-cache", action="store_true", help="Recompute all embeddings without reading/writing cache.")
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR, help="Directory for cached embeddings.")
    parser.add_argument("--alpha", type=float, default=0.85, help="Dense weight in weighted hybrid (default: 0.85).")
    parser.add_argument("--rerank-model", type=str, default=None, help="Optional Ollama model to rerank Top-40.")
    parser.add_argument("--out", type=Path, default=None, help="Optional path to save full JSON evaluation results.")
    args = parser.parse_args()

    cache_dir = None if args.no_cache else args.cache_dir
    api = gemini_client()

    gem_sanity = sanity_check(GEMINI_MODEL, lambda texts: gemini_embed(api, texts))
    oll_sanity = sanity_check(OLLAMA_MODEL, ollama_embed)

    events = fetch_events()
    assert events, "No non-noise events found in database. Run seed_v2.py first."
    doc_texts = [e["text"] for e in events]

    gem_doc_vecs, gem_doc_ms, gem_doc_cached = load_or_compute_embeddings(
        "gemini_docs", f"{GEMINI_MODEL}@{GEMINI_DIMS}", doc_texts, GEMINI_BATCH, lambda t: gemini_embed(api, t), cache_dir
    )
    oll_doc_vecs, oll_doc_ms, oll_doc_cached = load_or_compute_embeddings(
        "ollama_docs", f"{OLLAMA_MODEL}@{OLLAMA_DIMS}", doc_texts, OLLAMA_BATCH, ollama_embed, cache_dir
    )

    events_by_project_gem: dict[str, list[tuple[str, list[float]]]] = {}
    events_by_project_oll: dict[str, list[tuple[str, list[float]]]] = {}
    docs_by_project: dict[str, list[tuple[str, str]]] = {}
    doc_lookup_by_project: dict[str, dict[str, str]] = {}
    for ev, gv, ov in zip(events, gem_doc_vecs, oll_doc_vecs):
        code = ev["project_code"]
        events_by_project_gem.setdefault(code, []).append((ev["fixture_id"], gv))
        events_by_project_oll.setdefault(code, []).append((ev["fixture_id"], ov))
        docs_by_project.setdefault(code, []).append((ev["fixture_id"], ev["text"]))
        doc_lookup_by_project.setdefault(code, {})[ev["fixture_id"]] = ev["text"]

    bm25_by_project = {code: BM25Index(docs) for code, docs in docs_by_project.items()}

    escalations = json.loads((DATA / "queries" / "escalations.json").read_text(encoding="utf-8"))
    truth = json.loads((DATA / "evaluation" / "ground_truth.json").read_text(encoding="utf-8"))

    query_meta: list[tuple[str, str, str, set[str]]] = []
    for esc in escalations:
        code = esc["project_code"]
        must = set(
            next(c for c in truth["cases"] if c["project_code"] == code)
            ["retrieval_expectations"]["must_retrieve_fixture_ids"]
        )
        texts = [esc["complaint_text"], *esc["client_vocabulary_variants"]]
        labels = ["complaint"] + [f"variant{i}" for i in range(1, len(texts))]
        for label, text in zip(labels, texts):
            query_meta.append((code, label, text, must))

    gem_q_texts = [gemini_query(t) for _, _, t, _ in query_meta]
    oll_q_texts = [ollama_query(t) for _, _, t, _ in query_meta]

    gem_q_vecs, gem_q_ms, gem_q_cached = load_or_compute_embeddings(
        "gemini_queries", f"{GEMINI_MODEL}@{GEMINI_DIMS}", gem_q_texts, GEMINI_BATCH, lambda t: gemini_embed(api, t), cache_dir
    )
    oll_q_vecs, oll_q_ms, oll_q_cached = load_or_compute_embeddings(
        "ollama_queries", f"{OLLAMA_MODEL}@{OLLAMA_DIMS}", oll_q_texts, OLLAMA_BATCH, ollama_embed, cache_dir
    )

    per_query: list[dict] = []
    for (code, label, raw_text, must), gqv, oqv in zip(query_meta, gem_q_vecs, oll_q_vecs):
        gem_res, _ = score_query(gqv, events_by_project_gem[code], must)
        oll_res, oll_scored = score_query(oqv, events_by_project_oll[code], must)
        bm25_scored = bm25_by_project[code].score_all(raw_text)
        hyb_res = score_weighted_hybrid(oll_scored, bm25_scored, must, alpha=args.alpha)

        row: dict = {
            "project_code": code,
            "label": label,
            "query_text": raw_text,
            "gemini": gem_res,
            "ollama": oll_res,
            "hybrid": hyb_res,
        }
        if args.rerank_model:
            reranked = rerank_top_k_ollama(
                args.rerank_model, raw_text, oll_scored, doc_lookup_by_project[code], top_k=40
            )
            row["rerank"] = evaluate_ranking(reranked, must)
        per_query.append(row)

    print_summary(
        gem_sanity, oll_sanity,
        gem_doc_ms, oll_doc_ms,
        gem_q_ms, oll_q_ms,
        gem_doc_cached and gem_q_cached,
        oll_doc_cached and oll_q_cached,
        per_query,
        args.alpha,
        args.rerank_model,
    )

    if args.out is not None:
        overall = {
            "gemini": aggregate_metrics([r["gemini"] for r in per_query]),
            "ollama": aggregate_metrics([r["ollama"] for r in per_query]),
            "hybrid": aggregate_metrics([r["hybrid"] for r in per_query]),
        }
        if args.rerank_model:
            overall["rerank"] = aggregate_metrics([r["rerank"] for r in per_query])
        report = {
            "models": {
                "gemini": {"name": GEMINI_MODEL, "dims": GEMINI_DIMS},
                "ollama": {"name": OLLAMA_MODEL, "dims": OLLAMA_DIMS},
                "hybrid": {"alpha": args.alpha},
                "rerank_model": args.rerank_model,
            },
            "overall": overall,
            "per_query": per_query,
        }
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nSaved detailed results to {args.out}")


if __name__ == "__main__":
    main()