"""Compare ingested events with seed/events.jsonl (evaluation only; ingest.py never reads it)."""
from __future__ import annotations

import json
from collections import Counter

from db import DATA, connect


def load(path):
    return [json.loads(line) for line in (DATA / path).read_text(encoding="utf-8").splitlines() if line.strip()]


def pct(n, d):
    return f"{n}/{d} ({100 * n / d if d else 0:.1f}%)"


def main() -> None:
    gold = {(e["project_code"], e["source_channel"], e["external_event_id"]): e for e in load("seed/events.jsonl")}
    raw = load("raw_inputs/raw_inputs.jsonl")
    with connect() as conn:
        rows = conn.execute(
            "SELECT p.project_code, e.source_channel, e.external_event_id, a.full_name, e.is_noise, e.event_type, "
            "e.raw_payload->'source_raw'->'merged_message_ids', par.external_event_id "
            "FROM events e JOIN projects p ON p.id = e.project_id LEFT JOIN actors a ON a.id = e.actor_id "
            "LEFT JOIN events par ON par.id = e.parent_event_id").fetchall()
        commits = {r[:3]: r[3:] for r in conn.execute(
            "SELECT p.project_code, e.source_channel, e.external_event_id, c.status, r.external_event_id FROM commitments c "
            "LEFT JOIN events r ON r.id = c.resolution_event_id "
            "JOIN events e ON e.id = c.source_event_id JOIN projects p ON p.id = c.project_id")}
    got = {r[:3]: r[3:] for r in rows}
    both = [k for k in gold if k in got]

    replays = sum(r["delivery_attempt"] > 1 for r in raw)
    print(f"events: {len(got)} (expected {len(gold)}), missing {len(gold) - len(both)}, extra {len(got.keys() - gold.keys())}")
    print(f"replay deliveries in raw input: {replays}; duplicate keys in DB: {len(rows) - len(got)}")
    split = {k: set(g["raw_payload"]["source_raw"]["merged_message_ids"]) for k, g in gold.items()
             if g["raw_payload"]["source_raw"].get("merged_message_ids")}
    ok = sum(k in got and set(got[k][3] or []) == ids for k, ids in split.items())
    print(f"split chat pairs merged: {ok}/{len(split)}")
    print(f"actor_id accuracy: {pct(sum(got[k][0] == gold[k]['actor_full_name'] for k in both), len(both))}")

    tp = sum(got[k][1] and gold[k]["is_noise"] for k in both)
    fp = sum(got[k][1] and not gold[k]["is_noise"] for k in both)
    fn = sum(not got[k][1] and gold[k]["is_noise"] for k in both)
    precision, recall = tp / (tp + fp or 1), tp / (tp + fn or 1)
    print(f"noise filter: precision {precision:.3f}, recall {recall:.3f}, "
          f"F1 {2 * precision * recall / (precision + recall or 1):.3f} (signal lost as noise: {fp}, noise kept: {fn})")

    print(f"event_type accuracy: {pct(sum(got[k][2] == gold[k]['event_type'] for k in both), len(both))}")
    confusion = Counter((gold[k]["event_type"], got[k][2]) for k in both if got[k][2] != gold[k]["event_type"])
    for (want, have), n in confusion.most_common():
        print(f"  {want:13s} -> {have:13s} {n}")

    ids = {g["fixture_id"]: k for k, g in gold.items()}
    linked = [k for k in both if gold[k]["parent_fixture_id"]]
    right = sum(got[k][4] == ids[gold[k]["parent_fixture_id"]][2] for k in linked)
    predicted = sum(got[k][4] is not None for k in both)
    print(f"parent links: recall {pct(right, len(linked))}, precision {pct(right, predicted)}")

    commitments = json.loads((DATA / "seed" / "commitments.json").read_text(encoding="utf-8"))
    want = {ids[c["source_fixture_id"]]: c for c in commitments}
    found = [k for k in want if k in commits]
    print(f"commitments: found {pct(len(found), len(want))} of gold, {len(commits)} rows in DB")
    print(f"commitments.status accuracy (on found): {pct(sum(commits[k][0] == want[k]['status'] for k in found), len(found))}")
    for (expected, actual), n in Counter((want[k]["status"], commits[k][0]) for k in found
                                         if commits[k][0] != want[k]["status"]).most_common():
        print(f"  {expected:8s} -> {actual:8s} {n}")
    evidenced = [k for k in found if want[k]["resolution_fixture_id"]]
    right = sum(commits[k][1] == ids[want[k]["resolution_fixture_id"]][2] for k in evidenced)
    print(f"resolution event accuracy: {pct(right, len(evidenced))}")


if __name__ == "__main__":
    main()
