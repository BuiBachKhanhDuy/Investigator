"""Checks for ingest.py: no model calls. The DB test rolls back. python test/test_ingest.py (or pytest)."""
import json
import sys
import tempfile
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ingest  # noqa: E402
from db import DATA, connect  # noqa: E402
from embed import MODELS, PRIMARY, to_pg  # noqa: E402
from ingest import (ExtractedEvent, ProjectPass2Result, due_date, event_key, guard, parse_ts,  # noqa: E402
                    prepare, strip_quotes,
                    Promised, Promises, guard_promises)


def test_prepare_and_helpers():
    raw = [json.loads(line) for line in
           (DATA / "raw_inputs" / "raw_inputs.jsonl").read_text(encoding="utf-8").splitlines()]
    events = prepare(raw)
    assert len(raw) == 483 and len(events) == 448, len(events)
    assert sum("merged_message_ids" in e["source_raw"] for e in events) == 14
    assert not any("merged_message_ids" in r["source_raw"] for r in raw), "prepare() mutated its input"
    assert strip_quotes("New.\n\nOn Monday, A wrote:\n> I promise Friday") == "New."
    assert due_date("2026-12-04", "2026-11-01T00:00:00Z").isoformat() == "2026-12-04T23:59:00+07:00", "the end of the day in Vietnam"
    assert due_date("2026-12-04T00:00:00Z", "2026-11-01T00:00:00Z").isoformat() == "2026-12-04T23:59:00+07:00"
    assert due_date("soon", "2026-11-01T00:00:00Z") is None
    assert due_date("2026-10-01", "2026-11-01T00:00:00Z") is None


def test_live_message_without_dataset_fields():
    live = {"project_code": "P", "source_channel": "CHAT", "external_event_id": "1.2", "actor_handle": "@a",
            "occurred_at": "2026-11-01T00:00:00Z", "raw_content": "hi"}
    (event,) = prepare([live])
    assert event_key(event) == "P|CHAT|1.2"
    assert event_key({**event, "fixture_id": "C1-001"}) == "C1-001"


def test_message_without_sender_or_with_bad_fields():
    base = {"project_code": "P", "source_channel": "CHAT", "external_event_id": "1", "raw_content": "hi",
            "occurred_at": "2026-11-01T00:00:00Z"}
    events = prepare([base, {**base, "external_event_id": "2", "raw_content": "other person"}])
    assert [e["actor_handle"] for e in events] == ["unknown", "unknown"], "unnamed senders were merged"
    for broken, word in (({**base, "occurred_at": None}, "occurred_at"), ({**base, "source_channel": "SMS"}, "SMS")):
        try:
            prepare([broken])
        except ValueError as err:
            assert word in str(err), err
            continue
        raise AssertionError(f"accepted {broken}")


def test_every_identity_resolves():
    identities = json.loads((DATA / "seed" / "actor_identities.json").read_text(encoding="utf-8"))
    with connect() as conn:
        stored = {(c, h): name for c, h, name in conn.execute(
            "SELECT i.channel, i.external_handle, a.full_name FROM actor_identities i "
            "JOIN actors a ON a.id = i.actor_id")}
    wrong = [i for i in identities if stored.get((i["channel"], i["external_handle"])) != i["actor_full_name"]]
    assert len(identities) == 76 and not wrong, wrong


def test_guard():
    times = [parse_ts(f"2026-11-0{d}T00:00:00Z") for d in (1, 2, 3)]
    links = [(1, 0), (2, 5), (0, 1), (1, 1), (2, -1)]  # only the first is valid
    parents = guard(ProjectPass2Result(parent_links=[{"child_idx": c, "parent_idx": p} for c, p in links]), times)
    assert parents == {1: 0}, parents
    only_links = ProjectPass2Result(
        parent_links=[{"child_idx": 2, "parent_idx": 1}, {"child_idx": 1, "parent_idx": 0}])
    assert guard(only_links, times, {2: 0}) == {2: 0, 1: 0}, "pass 1 link must win, pass 2 fills the rest"
    assert guard(only_links, times, {1: 2}) == {2: 1, 1: 0}, "an invalid pass 1 link is replaced"


def test_incomplete_answer_is_never_cached():
    def reply(*refs):
        text = json.dumps([{"ref": r, "event_type": "CHATTER", "is_noise": True, "tags": [], "summary": "s",
                            "confidence_score": 1} for r in refs])
        answer = type("R", (), {"text": text})()
        models = type("M", (), {"generate_content": lambda self, **request: answer})()
        return lambda **options: type("C", (), {"models": models})()

    from google import genai
    saved = ingest.ROOT, ingest.MODEL, genai.Client
    with tempfile.TemporaryDirectory() as tmp:
        ingest.ROOT, ingest.MODEL = Path(tmp), "gemini-fake"
        call = lambda: ingest.call_model("system", "user", list[ExtractedEvent], {"E001", "E002"})  # noqa: E731
        files = lambda: list(Path(tmp).glob(".extract_cache/*.json"))  # noqa: E731
        try:
            genai.Client = reply("E001")
            try:
                call()
                raise AssertionError("incomplete answer accepted")
            except SystemExit:
                pass
            assert not files(), "incomplete answer was cached"
            genai.Client = reply("E001", "E002")
            assert len(call()) == 2 and len(files()) == 1
            files()[0].write_text("[]", encoding="utf-8")  # a bad file from an older run is asked again
            assert len(call()) == 2
        finally:
            ingest.ROOT, ingest.MODEL, genai.Client = saved


def test_reset_with_limit_is_refused():
    saved = sys.argv, ingest.connect
    sys.argv, ingest.connect = ["ingest.py", "--reset", "--limit", "20"], None  # must stop before the DB
    try:
        ingest.main()
        raise AssertionError("accepted")
    except SystemExit as stop:
        assert stop.code == 2
    finally:
        sys.argv, ingest.connect = saved


def test_second_ingest_changes_nothing():
    code = "TEST-IDEMPOTENCY"

    def event(n, kind, parent=None):
        return {"project_code": code, "source_channel": "EMAIL", "external_event_id": f"<{code}-{n}>",
                "actor_handle": "nobody@example.com", "occurred_at": f"2026-11-0{n}T00:00:00Z", "source_raw": {},
                "raw_content": f"message {n}", "parent": parent,
                "out": ExtractedEvent(ref=f"E00{n}", event_type=kind, is_noise=kind == "CHATTER", tags=["t"],
                                      summary=f"summary {n}", confidence_score=1)}

    first = event(1, "DECISION")
    events = [first, event(2, "PROMISE", first), event(3, "STATUS_UPDATE"), event(4, "CHATTER", first)]
    saved = ingest.call_model  # Pass 2 adds the one link Pass 1 does not have: event 3 -> event 2
    ingest.call_model = lambda *a: ProjectPass2Result(parent_links=[{"child_idx": 2, "parent_idx": 1},
                                                                    {"child_idx": 1, "parent_idx": 0}])
    conn = connect()
    try:
        project_id = uuid.uuid4()
        conn.execute("INSERT INTO projects (id, project_code, project_name, client_name) VALUES (%s,%s,'t','t')",
                     (project_id, code))
        projects = {code: (project_id, "t", "t")}

        def ingest_once(batch):
            ingest.persist(conn, batch, projects, {}, reset=False)
            links = {e["id"]: e["parent"]["id"] if e["parent"] else None for e in batch}
            ingest.link_project(conn, code, project_id, links)

        def snapshot():
            return conn.execute(
                "SELECT e.external_event_id, p.external_event_id, e.embedding IS NOT NULL, "
                "e.raw_payload ? 'link_agreed' FROM events e "
                "LEFT JOIN events p ON p.id = e.parent_event_id WHERE e.project_id = %s ORDER BY 1",
                (project_id,)).fetchall()

        ingest_once(events)
        assert [r[1] and r[1][-3:] for r in snapshot()] == [None, "-1>", "-2>", "-1>"], snapshot()
        # only 2 -> 1 was chosen by both passes; 3 -> 2 is Pass 2 alone and 4 is noise
        assert [r[3] for r in snapshot()] == [False, True, False, False], snapshot()
        conn.execute("UPDATE events SET embedding = %s::vector WHERE project_id = %s AND NOT is_noise",
                     (to_pg([0.1] * MODELS[PRIMARY][1]), project_id))
        before = snapshot()
        ingest_once(events)
        assert snapshot() == before, (before, snapshot())
        assert len(before) == 4 and sum(r[2] for r in before) == 3
        ingest_once(events[:1])  # like --limit: links outside the run stay
        assert snapshot() == before, (before, snapshot())
    finally:
        conn.rollback()
        conn.close()
        ingest.call_model = saved


def promised(ref, by, text, due=None, status="PENDING", proof=None):
    return Promised(source_ref=ref, promised_by=by, deliverable=text, due_date=due, status=status, proof_ref=proof)


def test_guard_promises():
    messages = [(n, parse_ts(f"2026-11-0{n}T00:00:00Z")) for n in (1, 2, 3)]
    people = {"A": "id-a", "B": "id-b"}
    rows = guard_promises([
        promised("E2", "A", "send it", "2026-11-05", "KEPT", "E3"),
        promised("E2", "B", "test it", None, "KEPT", "E1"),      # proof older than the promise
        promised("E2", "Nobody", "ship it", "2026-11-05", "BROKEN"),
        promised("E2", "A", "Send it"),                           # the same promise twice
        promised("E9", "A", "no such message"),
        promised("E1", "A", "late", "2027-01-01", "BROKEN"),      # not due yet and nothing proves it
    ], messages, people)
    assert [(r["source_event_id"], r["promised_by"], r["status"], r["resolution_event_id"]) for r in rows] == [
        (2, "id-a", "KEPT", 3), (2, "id-b", "PENDING", None), (2, None, "BROKEN", None), (1, "id-a", "PENDING", None)]


def test_reading_promises_again_keeps_what_a_person_checked():
    answer = {"promises": [promised("E1", "A", "send it"), promised("E1", "B", "test it"),
                           promised("E2", "B", "ship it")]}
    saved = ingest.call_model
    ingest.call_model = lambda *a: Promises(**answer)
    conn = connect()
    try:
        project, event = uuid.uuid4(), uuid.uuid4()
        conn.execute("INSERT INTO projects (id, project_code, project_name, client_name) VALUES (%s,'TEST-PROMISE','t','t')",
                     (project,))
        actors = {}
        for name in ("A", "B"):
            actors[name] = uuid.uuid4()
            conn.execute("INSERT INTO actors (id, full_name, role) VALUES (%s,%s,'DEV')", (actors[name], name))
            conn.execute("INSERT INTO events (id, project_id, actor_id, source_channel, external_event_id, event_type, "
                         "occurred_at, summary, raw_content) VALUES (%s,%s,%s,'CHAT',%s,'PROMISE',%s,'s','r')",
                         (event if name == "A" else uuid.uuid4(), project, actors[name], name,
                          "2026-11-01T00:00:00Z" if name == "A" else "2026-11-02T00:00:00Z"))
        rows = lambda: conn.execute("SELECT description, promised_by, review IS NOT NULL FROM commitments "
                                    "WHERE project_id = %s ORDER BY 1", (project,)).fetchall()
        ingest.extract_promises(conn, "TEST-PROMISE", project)
        assert rows() == [("send it", actors["A"], False), ("ship it", actors["B"], False),
                          ("test it", actors["B"], False)]
        # a person moves "send it" from A to B; the model says A again, and rewords the other message's promise
        conn.execute("UPDATE commitments SET promised_by = %s, review = %s::jsonb WHERE project_id = %s "
                     "AND description = 'send it'", (actors["B"], json.dumps({"by": "T"}), project))
        answer["promises"][2] = promised("E2", "B", "ship it today")
        ingest.extract_promises(conn, "TEST-PROMISE", project)
        assert rows() == [("send it", actors["B"], True), ("ship it today", actors["B"], False),
                          ("test it", actors["B"], False)], rows()
    finally:
        conn.rollback()
        conn.close()
        ingest.call_model = saved


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
    print("OK")
