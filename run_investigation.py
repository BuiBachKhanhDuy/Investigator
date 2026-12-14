"""Run investigate_cte.sql for every escalation text and score it against ground_truth.json (evaluation only)."""
from __future__ import annotations

import json
import math
import re
from collections import Counter

from psycopg import RawCursor  # keeps the $1..$4 placeholders of the .sql file

from db import DATA, ROOT, connect
from embed import PRIMARY, embed, to_pg


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def embed_vocabulary(vocabulary: list[str], model: str = PRIMARY,
                     patient: bool = False) -> dict[str, list[float]]:
    if not vocabulary:
        return {}
    prompts = [f"topic tag: {t.replace('_', ' ')}" for t in vocabulary]
    return dict(zip(vocabulary, embed(prompts, model, patient=patient)))


def extract_tags(
    text: str,
    q_vector: list[float],
    vocab_vecs: dict[str, list[float]],
    top_k: int = 6,
) -> list[str]:
    """Select top-K tags by semantic similarity + small exact-word bonus."""
    if not vocab_vecs:
        return []
    words = set(re.findall(r"[a-z0-9]+", text.lower()))
    scored = []
    for tag, t_vec in vocab_vecs.items():
        sim = cosine(q_vector, t_vec)
        bonus = 0.10 if (words & set(tag.split("_"))) else 0.0
        scored.append((sim + bonus, tag))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [tag for _, tag in scored[:top_k]]


def main() -> None:
    sql = (ROOT / "investigate_cte.sql").read_text(encoding="utf-8")
    escalations = json.loads((DATA / "queries" / "escalations.json").read_text(encoding="utf-8"))
    truth = json.loads((DATA / "evaluation" / "ground_truth.json").read_text(encoding="utf-8"))

    with connect() as conn:
        for esc in escalations:
            code = esc["project_code"]
            expected = next(c for c in truth["cases"] if c["project_code"] == code)["retrieval_expectations"]
            project = conn.execute("SELECT id FROM projects WHERE project_code = %s", (code,)).fetchone()[0]
            fixtures = dict(
                conn.execute("SELECT id, raw_payload->>'fixture_id' FROM events WHERE project_id = %s", (project,)).fetchall()
            )
            vocabulary = [
                r[0]
                for r in conn.execute(
                    "SELECT DISTINCT unnest(tags) FROM events WHERE project_id = %s AND NOT is_noise", (project,)
                )
            ]
            vocab_vecs = embed_vocabulary(vocabulary)
            texts = [esc["complaint_text"], *esc["client_vocabulary_variants"]]
            labels = ["complaint"] + [f"variant{i}" for i in range(1, len(texts))]
            reference = esc["reference_date"] + "T23:59:59Z"

            for label, text, vector in zip(labels, texts, embed(texts, query=True)):
                tags = extract_tags(text, vector, vocab_vecs)
                rows = RawCursor(conn).execute(
                    sql, [project, to_pg(vector), tags, reference]
                ).fetchall()
                got = {fixtures[r[1]] for r in rows}
                must = set(expected["must_retrieve_fixture_ids"])
                forbidden = set(expected["must_not_retrieve_fixture_ids"])
                print(
                    f"{code} {label:10s}: events={len(got)} must={len(must & got)}/{len(must)} "
                    f"forbidden={len(got & forbidden)} missing={sorted(must - got)} "
                    f"tags={tags}"
                )


if __name__ == "__main__":
    main()