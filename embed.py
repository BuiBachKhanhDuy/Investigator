"""Embed non-noise events that have no embedding yet (qwen3-embedding:4b, 2560 dims). --all re-embeds every one."""
from __future__ import annotations

import sys
from datetime import timezone

import requests

from db import connect

MODEL = "qwen3-embedding:4b"
DIMS = 2560
BATCH = 32
OLLAMA_URL = "http://localhost:11434/api/embed"


def event_text(title, at, actor, role, channel, event_type, tags, summary, parent_summary, raw) -> str:
    """Format event metadata, summary, parent context, and raw content for embedding."""
    follows = f" Follows: {parent_summary}" if parent_summary else ""
    body = (
        f"{at.astimezone(timezone.utc):%d %B %Y}. {actor} ({role}), {channel}, {event_type}. "
        f"Topics: {', '.join(tags)}. {summary}{follows}\n{raw}"
    )
    return f"title: {title or 'none'} | text: {body}"


def query(text: str) -> str:
    return f"Instruct: Given an investigation query, retrieve relevant event logs and messages\nQuery: {text}"


def ollama_post(url: str, payload: dict, timeout: float) -> dict:
    """POST to the local Ollama server; the usual failures become errors that say what to do."""
    try:
        response = requests.post(url, json=payload, timeout=timeout)
    except requests.ConnectionError as err:
        raise RuntimeError(f"Cannot reach Ollama at {url}. Start it with `ollama serve`.") from err
    except requests.Timeout as err:
        raise RuntimeError(f"Ollama did not answer within {timeout}s ({url}, model {payload['model']}). "
                           "Check `ollama ps`: a model running partly on CPU is very slow.") from err
    if response.status_code == 404:
        raise RuntimeError(f"Ollama has no model {payload['model']}. Run `ollama pull {payload['model']}`.")
    if not response.ok:
        raise RuntimeError(f"Ollama {response.status_code}: {response.text[:300]}")
    return response.json()


def embed(texts: list[str], keep_alive: int | str = -1, cpu: bool = False,
          usage: dict | None = None) -> list[list[float]]:
    """usage, if given, receives the token count. cpu=True leaves the GPU to the chat model: an 8 GB card cannot hold both, and swapping costs 5-15 s."""
    body = ollama_post(OLLAMA_URL, {"model": MODEL, "input": texts, "dimensions": DIMS, "keep_alive": keep_alive,
                                    **({"options": {"num_gpu": 0}} if cpu else {})}, 300)
    vectors = body["embeddings"]
    if usage is not None:
        usage["tokens"] = body.get("prompt_eval_count")
    assert len(vectors) == len(texts), f"sent {len(texts)} texts, got {len(vectors)} vectors"
    assert all(len(v) == DIMS for v in vectors), f"expected {DIMS} dims, got {len(vectors[0])}"
    return vectors


def to_pg(vector: list[float]) -> str:
    return "[" + ",".join(map(str, vector)) + "]"


SELECT_FOR_EMBEDDING = (  # id, then event_text()'s arguments; append a WHERE clause
    "SELECT e.id, coalesce(e.raw_payload->'source_raw'->>'subject', e.raw_payload->'source_raw'->>'title'), "
    "e.occurred_at, a.full_name, a.role, e.source_channel, e.event_type, e.tags, e.summary, p.summary, "
    "e.raw_content FROM events e "
    "LEFT JOIN actors a ON a.id = e.actor_id "
    "LEFT JOIN events p ON p.id = e.parent_event_id "
)


def main() -> None:
    sql = SELECT_FOR_EMBEDDING + "WHERE NOT e.is_noise AND e.embedding IS NULL ORDER BY e.occurred_at"
    with connect() as conn:
        if "--all" in sys.argv:
            conn.execute("UPDATE events SET embedding = NULL WHERE embedding IS NOT NULL")
        rows = conn.execute(sql).fetchall()
        for start in range(0, len(rows), BATCH):
            batch = rows[start:start + BATCH]
            vectors = embed([event_text(*row[1:]) for row in batch])
            conn.cursor().executemany(
                "UPDATE events SET embedding = %s::vector WHERE id = %s",
                [(to_pg(v), row[0]) for v, row in zip(vectors, batch)],
            )
            conn.commit()
            print(f"embedded {start + len(batch)}/{len(rows)}")
    print("done" if rows else "nothing to embed")


if __name__ == "__main__":
    main()