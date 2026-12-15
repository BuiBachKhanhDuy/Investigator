"""Compare ingested events with seed/events.jsonl (evaluation only; ingest.py never reads it)."""
from __future__ import annotations

import json
from collections import Counter

from db import DATA, connect


def load(path):
    return [json.loads(line) for line in (DATA / path).read_text(encoding="utf-8").splitlines() if line.strip()]


def pct(n, d):
    return f"{n}/{d} ({100 * n / d if d else 0:.1f}%)"


def relation(child: dict, parent: dict, by_id: dict) -> str | None:
    """How a predicted parent is related to the child in the gold data, strictest first; None if unrelated."""
    if parent["fixture_id"] == child["parent_fixture_id"]:
        return "exact"
    step = child
    while step["parent_fixture_id"]:
        step = by_id[step["parent_fixture_id"]]
        if step is parent:
            return "earlier cause in the gold chain"
    if child["thread_ref"] and child["thread_ref"] == parent["thread_ref"]:
        return "same thread"
    return "shared tag" if set(child["tags"]) & set(parent["tags"]) else None


def main() -> None:
    gold = {(e["project_code"], e["source_channel"], e["external_event_id"]): e for e in load("seed/events.jsonl")}
    raw = load("raw_inputs/raw_inputs.jsonl")
    with connect() as conn:
        rows = conn.execute(
            "SELECT p.project_code, e.source_channel, e.external_event_id, a.full_name, e.is_noise, e.event_type, "
            "e.raw_payload->'source_raw'->'merged_message_ids', par.external_event_id "
            "FROM events e JOIN projects p ON p.id = e.project_id LEFT JOIN actors a ON a.id = e.actor_id "
            "LEFT JOIN events par ON par.id = e.parent_event_id").fetchall()
        commits = conn.execute(
            "SELECT p.project_code, e.source_channel, e.external_event_id, a.full_name, c.status, r.external_event_id, "
            "c.due_date FROM commitments c LEFT JOIN actors a ON a.id = c.promised_by "
            "LEFT JOIN events r ON r.id = c.resolution_event_id "
            "JOIN events e ON e.id = c.source_event_id JOIN projects p ON p.id = c.project_id").fetchall()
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

    signal = [k for k in both if not gold[k]["is_noise"]]  # three quarters is CHATTER, which lifts the overall number
    print(f"event_type accuracy: {pct(sum(got[k][2] == gold[k]['event_type'] for k in both), len(both))}; signal messages "
          f"only {pct(sum(got[k][2] == gold[k]['event_type'] for k in signal), len(signal))}")
    confusion = Counter((gold[k]["event_type"], got[k][2]) for k in both if got[k][2] != gold[k]["event_type"])
    for (want, have), n in confusion.most_common():
        print(f"  {want:13s} -> {have:13s} {n}")

    ids = {g["fixture_id"]: k for k, g in gold.items()}
    linked = [k for k in both if gold[k]["parent_fixture_id"]]
    right = sum(got[k][4] == ids[gold[k]["parent_fixture_id"]][2] for k in linked)
    predicted = sum(got[k][4] is not None for k in both)
    print(f"parent links, exact parent: recall {pct(right, len(linked))}, precision {pct(right, predicted)}")

    # second score: any related event counts (ancestor, same thread or shared tag)
    by_id = {g["fixture_id"]: g for g in gold.values()}
    by_external = {(k[0], k[2]): g for k, g in gold.items()}
    how, chance = {}, []
    for k in both:
        if got[k][4] is None:
            continue
        child, parent = gold[k], by_external.get((k[0], got[k][4]))
        how[k] = relation(child, parent, by_id) if parent else None
        # baseline: the share of earlier signal events that would also pass, i.e. a random pick
        earlier = [g for g in gold.values() if g["project_code"] == k[0] and not g["is_noise"]
                   and g["occurred_at"] < child["occurred_at"]]
        chance.append(sum(relation(child, g, by_id) is not None for g in earlier) / len(earlier) if earlier else 0)
    related = sum(v is not None for v in how.values())
    print(f"parent links, same thread or topic: recall {pct(sum(how.get(k) is not None for k in linked), len(linked))}, "
          f"precision {pct(related, predicted)}; a random earlier event would score {100 * sum(chance) / (len(chance) or 1):.1f}%")
    for name, n in Counter(v or "unrelated" for v in how.values()).most_common():
        print(f"  {name:31s} {n}")

    gold_promises = json.loads((DATA / "seed" / "commitments.json").read_text(encoding="utf-8"))
    matched, used = [], set()
    for want in gold_promises:  # a row from the same message; prefer the same promiser, then the same due day
        key = ids[want["source_fixture_id"]]
        due = (want["due_date"] or "")[:10]
        near = [(i, c) for i, c in enumerate(commits) if c[:3] == key and i not in used]
        if near:
            i, row = max(near, key=lambda x: (x[1][3] == want["promised_by_full_name"], str(x[1][6] or "")[:10] == due))
            used.add(i)
            matched.append((want, row, due))
    n = len(matched)
    print(f"promises: found {pct(n, len(gold_promises))} of gold, {len(commits)} rows in DB")
    print(f"  promiser correct {pct(sum(r[3] == w['promised_by_full_name'] for w, r, _ in matched), n)}, "
          f"due day correct {pct(sum(str(r[6] or '')[:10] == d for _, r, d in matched), n)}, "
          f"status correct {pct(sum(r[4] == w['status'] for w, r, _ in matched), n)}")
    evidenced = [(w, r) for w, r, _ in matched if w["resolution_fixture_id"]]
    right = sum(r[5] == ids[w["resolution_fixture_id"]][2] for w, r in evidenced)
    print(f"  resolution message correct {pct(right, len(evidenced))}")
    fixture = {k: g["fixture_id"] for k, g in gold.items()}
    print(f"rows beyond gold, to be read by a person: {len(commits) - n}")
    for i, c in enumerate(commits):
        if i not in used:
            print(f"  {fixture.get(c[:3], '?')} {c[3]} {c[4]}")


if __name__ == "__main__":
    main()
