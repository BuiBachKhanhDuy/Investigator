"""Load dataset v2 seed/ into PostgreSQL. Safe to re-run: ids are deterministic and every insert is an upsert."""
import json
import uuid
from psycopg.types.json import Jsonb
from db import DATA, connect


def uid(*parts):
    return uuid.uuid5(uuid.NAMESPACE_URL, "investigator:" + "|".join(parts))


def load(name):
    text = (DATA / "seed" / name).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()] if name.endswith(".jsonl") else json.loads(text)


def upsert(cur, table, row, conflict, keep=""):
    cols = list(row)
    sets = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c != "id" and c not in conflict)
    cur.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) "
                f"ON CONFLICT ({', '.join(conflict)}) DO UPDATE SET {sets}{keep}", list(row.values()))


def main():
    projects, actors, identities = load("projects.json"), load("actors.json"), load("actor_identities.json")
    events = sorted(load("events.jsonl"), key=lambda e: e["occurred_at"])  # parents before children
    commitments = load("commitments.json")
    event_ids = {e["fixture_id"]: uid("event", e["fixture_id"]) for e in events}
    handles = {(i["channel"], i["external_handle"]): uid("actor", i["actor_full_name"]) for i in identities}

    with connect() as conn, conn.cursor() as cur:  # one transaction: all or nothing
        for p in projects:
            upsert(cur, "projects", {"id": uid("project", p["project_code"]), **p}, ["project_code"])
        for a in actors:
            upsert(cur, "actors", {"id": uid("actor", a["full_name"]), **a}, ["id"])
        for i in identities:
            upsert(cur, "actor_identities", {
                "actor_id": uid("actor", i["actor_full_name"]),
                "channel": i["channel"], "external_handle": i["external_handle"]}, ["channel", "external_handle"])
        for e in events:
            actor_id = handles[(e["source_channel"], e["actor_handle"])]
            assert actor_id == uid("actor", e["actor_full_name"]), f"{e['fixture_id']}: wrong actor"
            parent = e["parent_fixture_id"]
            upsert(cur, "events", {
                "id": event_ids[e["fixture_id"]],
                "project_id": uid("project", e["project_code"]),
                "actor_id": actor_id,
                **{k: e[k] for k in ("source_channel", "external_event_id", "event_type", "is_noise",
                                     "occurred_at", "thread_ref", "tags", "summary", "raw_content")},
                "parent_event_id": event_ids[parent] if parent else None,
                # fixture_id has no column; ground_truth.json is keyed by it, so keep it in the payload
                "raw_payload": Jsonb({**e["raw_payload"], "fixture_id": e["fixture_id"]}),
            }, ["project_id", "source_channel", "external_event_id"],
                # drop a stale embedding when the embedded text changes
                keep=", embedding = CASE WHEN (events.summary, events.raw_content, events.tags, events.parent_event_id) "
                     "IS NOT DISTINCT FROM (EXCLUDED.summary, EXCLUDED.raw_content, EXCLUDED.tags, "
                     "EXCLUDED.parent_event_id) THEN events.embedding END, "
                     "embedding_gemini = CASE WHEN (events.summary, events.raw_content, events.tags, events.parent_event_id) "
                     "IS NOT DISTINCT FROM (EXCLUDED.summary, EXCLUDED.raw_content, EXCLUDED.tags, "
                     "EXCLUDED.parent_event_id) THEN events.embedding_gemini END")
        for c in commitments:
            res = c["resolution_fixture_id"]
            upsert(cur, "commitments", {
                "id": uid("commitment", c["source_fixture_id"]),
                "project_id": uid("project", c["project_code"]),
                "source_event_id": event_ids[c["source_fixture_id"]],
                "promised_by": uid("actor", c["promised_by_full_name"]),
                "promised_to": uid("actor", c["promised_to_full_name"]),
                "description": c["description"], "due_date": c["due_date"], "status": c["status"],
                "resolution_event_id": event_ids[res] if res else None}, ["id"])

        expected = {"projects": len(projects), "actors": len(actors), "actor_identities": len(identities),
                    "events": len(events), "commitments": len(commitments)}
        for table, n in expected.items():
            got = cur.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            print(f"{table}: {got}")
            assert got == n, f"{table}: expected {n}, got {got}"
        parents, noise, no_actor = cur.execute(
            "SELECT count(parent_event_id), count(*) FILTER (WHERE is_noise), "
            "count(*) FILTER (WHERE actor_id IS NULL) FROM events").fetchone()
        assert parents == sum(bool(e["parent_fixture_id"]) for e in events), "unresolved parent_event_id"
        assert no_actor == 0, "unresolved actor_id"
        print(f"parent links: {parents}, noise: {noise}\nOK: seed loaded")


if __name__ == "__main__":
    main()
