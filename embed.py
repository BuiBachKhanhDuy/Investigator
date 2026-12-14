"""Embed non-noise events (Cloudflare bge-m3, and gemini-embedding-2 as the standby). --all re-embeds every one.

The two models' vectors cannot be compared, so each has its own column and one run uses one model for everything.
"""
from __future__ import annotations

import sys
from datetime import timezone

from db import ENV, connect
from llm import ModelError, key, post, provider, with_retry, Failed

MODELS = {"@cf/baai/bge-m3": ("embedding", 1024),  # tried in this order: name -> (events column, dimensions)
          "gemini-embedding-2": ("embedding_gemini", 1536)}
PRIMARY = next(iter(MODELS))
BATCH = 32
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/"
CLOUDFLARE_URL = "https://api.cloudflare.com/client/v4/accounts/{}/ai/run/{}"


def event_text(title, at, actor, role, channel, event_type, tags, summary, parent_summary, raw) -> str:
    """Format event metadata, summary, parent context, and raw content for embedding."""
    follows = f" Follows: {parent_summary}" if parent_summary else ""
    body = (
        f"{at.astimezone(timezone.utc):%d %B %Y}. {actor} ({role}), {channel}, {event_type}. "
        f"Topics: {', '.join(tags)}. {summary}{follows}\n{raw}"
    )
    return f"title: {title or 'none'} | text: {body}"


def cloudflare(model: str, texts: list[str], is_query: bool):
    url = CLOUDFLARE_URL.format(ENV.get("CLOUDFLARE_ACCOUNT_ID", ""), model)
    response = post(url, {"Authorization": f"Bearer {key('cloudflare')}"}, {"text": texts})
    if not response.ok:
        raise Failed(response.status_code)
    out = response.json()["result"]
    return out["data"], (out.get("usage") or {}).get("prompt_tokens")


def gemini(model: str, texts: list[str], is_query: bool):
    if is_query:  # gemini-embedding-2 takes its instruction in the text; documents already read "title: | text:"
        texts = [f"task: search result | query: {t}" for t in texts]
    body = {"requests": [{"model": f"models/{model}", "content": {"parts": [{"text": t}]},
                          "outputDimensionality": MODELS[model][1]} for t in texts]}  # one request per text, or they merge
    response = post(f"{GEMINI_URL}{model}:batchEmbedContents", {"x-goog-api-key": key("gemini")}, body)
    if not response.ok:
        raise Failed(response.status_code)
    out = response.json()
    return [e["values"] for e in out["embeddings"]], (out.get("usageMetadata") or {}).get("promptTokenCount")


PROVIDERS = {"cloudflare": cloudflare, "gemini": gemini}


def embed(texts: list[str], model: str = PRIMARY, query: bool = False, usage: dict | None = None,
          patient: bool = False) -> list[list[float]]:
    """usage, if given, receives the token count (None when the API does not say). patient: bulk loading, which
    would rather wait out a per-minute limit than switch model."""
    vectors, tokens = [], 0
    for start in range(0, len(texts), BATCH):
        batch = texts[start:start + BATCH]
        got, used = with_retry(model, lambda: PROVIDERS[provider(model)](model, batch, query),
                               **({"attempts": 6, "max_wait": 90} if patient else {}))
        dims = MODELS[model][1]
        if len(got) != len(batch) or any(len(v) != dims for v in got):
            raise ModelError(f"sent {len(batch)} texts, did not get {len(batch)} vectors of {dims} numbers")
        vectors += got
        tokens = None if used is None or tokens is None else tokens + used
    if usage is not None:
        usage["tokens"] = tokens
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


def migrate(conn) -> None:
    """Databases made for the local 2560-dim model. Its vectors are dropped; embed.py rebuilds them."""
    kind, = conn.execute("SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
                         "WHERE attrelid = 'events'::regclass AND attname = 'embedding'").fetchone()
    if kind != f"vector({MODELS[PRIMARY][1]})":
        conn.execute(f"ALTER TABLE events ALTER COLUMN embedding TYPE vector({MODELS[PRIMARY][1]}) USING NULL")
    conn.execute("ALTER TABLE events ADD COLUMN IF NOT EXISTS embedding_gemini vector(1536)")


def warm_vocabulary(conn, model: str) -> None:
    """Embed each project's topic tags now, so an investigation only has to embed the complaint."""
    from investigator import cached_vocabulary, tag_vocabulary  # here: investigator imports this module
    for project_id, code in conn.execute("SELECT id, project_code FROM projects ORDER BY 2").fetchall():
        try:
            cached_vocabulary(code, tag_vocabulary(conn, project_id, "infinity"), model, patient=True)
        except ModelError as err:
            print(f"{model}: tags of {code} not cached, {err}")


def main() -> None:
    failed = []
    with connect() as conn:
        migrate(conn)
        if "--all" in sys.argv:
            conn.execute("UPDATE events SET " + ", ".join(f"{column} = NULL" for column, _ in MODELS.values()))
        conn.commit()
        for model, (column, _) in MODELS.items():
            rows = conn.execute(SELECT_FOR_EMBEDDING + f"WHERE NOT e.is_noise AND e.{column} IS NULL "
                                "ORDER BY e.occurred_at").fetchall()
            try:
                for start in range(0, len(rows), BATCH):
                    batch = rows[start:start + BATCH]
                    vectors = embed([event_text(*row[1:]) for row in batch], model, patient=True)
                    conn.cursor().executemany(f"UPDATE events SET {column} = %s::vector WHERE id = %s",
                                              [(to_pg(v), row[0]) for v, row in zip(vectors, batch)])
                    conn.commit()
                    print(f"{model}: embedded {start + len(batch)}/{len(rows)}")
            except ModelError as err:
                failed.append(model)
                print(f"{model}: stopped, {err}. Run again later for the rest.")
            if not rows:
                print(f"{model}: nothing to embed")
            if model not in failed:
                warm_vocabulary(conn, model)
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
