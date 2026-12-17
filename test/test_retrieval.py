"""Checks that nothing dated after the reference date is retrieved, counted or treated as known.
No model calls; the rows are made up and rolled back. python test/test_retrieval.py (or pytest)."""
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from psycopg import RawCursor  # noqa: E402

import app  # noqa: E402
import investigator  # noqa: E402
from db import ROOT, connect  # noqa: E402
from embed import MODELS, PRIMARY, to_pg  # noqa: E402
from llm import ModelError  # noqa: E402

CUTOFF = "2030-01-10T23:59:59+07:00"
LATE = "2030-03-01T23:59:59+07:00"
DIMS = MODELS[PRIMARY][1]
VECTOR = to_pg([0.1] * DIMS)


def seed(conn):
    project = uuid.uuid4()
    conn.execute("INSERT INTO projects (id, project_code, project_name, client_name) VALUES (%s,%s,'n','c')",
                 (project, f"TEST-{project.hex[:8]}"))
    events, promises = {}, {}

    def event(name, at, kind="STATUS_UPDATE", parent=None, tags=(), raw=None):
        events[name] = uuid.uuid4()
        conn.execute(
            "INSERT INTO events (id, project_id, source_channel, external_event_id, event_type, occurred_at, "
            "parent_event_id, summary, raw_content, tags, embedding) VALUES (%s,%s,'CHAT',%s,%s,%s,%s,%s,%s,%s,%s::vector)",
            (events[name], project, name, kind, at, events.get(parent), name, raw or name, list(tags), VECTOR))

    def promise(name, made, due, status, proof=None):
        event(name, made, "PROMISE")
        promises[name] = events[name]
        conn.execute(
            "INSERT INTO commitments (id, project_id, source_event_id, description, due_date, status, "
            "resolution_event_id) VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (uuid.uuid4(), project, events[name], name, due, status, events.get(proof)))

    event("ancient", "2000-01-01T09:00:00Z", tags=["past_tag"])
    event("old", "2030-01-02T09:00:00Z", tags=["early_tag"])
    event("on_the_line", "2030-01-10T23:59:59+07:00", "BLOCKER", parent="old")
    event("proof_early", "2030-01-05T09:00:00Z")
    event("proof_late", "2030-02-01T09:00:00Z", "BLOCKER", parent="on_the_line", tags=["late_tag"],
          raw="a very long later message " * 10_000)
    promise("kept_early", "2030-01-03T09:00:00Z", "2030-01-06T00:00:00Z", "KEPT", "proof_early")
    promise("kept_late", "2030-01-03T10:00:00Z", "2030-01-20T00:00:00Z", "KEPT", "proof_late")
    promise("broken_late", "2030-01-03T11:00:00Z", "2030-01-08T00:00:00Z", "BROKEN", "proof_late")
    promise("delayed_late", "2030-01-03T12:00:00Z", "2030-01-20T00:00:00Z", "DELAYED", "proof_late")
    promise("cancelled_late", "2030-01-03T13:00:00Z", "2030-01-20T00:00:00Z", "CANCELLED", "proof_late")
    promise("missed", "2030-01-03T14:00:00Z", "2030-01-08T00:00:00Z", "BROKEN")
    promise("not_due_yet", "2030-01-03T15:00:00Z", "2030-01-20T00:00:00Z", "BROKEN")
    promise("made_late", "2030-02-02T09:00:00Z", "2030-02-03T00:00:00Z", "PENDING")
    return project, events


def retrieve(conn, project, reference):
    cursor = RawCursor(conn)
    cursor.execute((ROOT / "investigate_cte.sql").read_text(encoding="utf-8"), [project, VECTOR, [], reference])
    names = [column.name for column in cursor.description]
    rows = [dict(zip(names, row)) for row in cursor.fetchall()]
    tracked = {r["summary"].split(": ", 1)[1]: r for r in rows if r["source_channel"] == "COMMITMENT_TRACKER"}
    return rows, tracked


def test_reference_date_limits_evidence():
    conn = connect()
    try:
        project, events = seed(conn)
        name_of = {i: n for n, i in events.items()}

        rows, promises = retrieve(conn, project, CUTOFF)
        seen = {name_of[r["event_id"]] for r in rows}
        assert not seen & {"proof_late", "made_late"}, seen
        assert {"old", "on_the_line", "proof_early"} <= seen, "an event dated exactly at the cutoff counts"
        assert {name: (r["event_type"], r["finding_type"]) for name, r in promises.items()} == {
            "kept_early": ("KEPT", "KEPT_COMMITMENT"),
            "kept_late": ("PENDING", "ACTIVE_COMMITMENT"),
            "broken_late": ("PENDING", "OVERDUE_COMMITMENT"),
            "delayed_late": ("PENDING", "ACTIVE_COMMITMENT"),
            "cancelled_late": ("PENDING", "ACTIVE_COMMITMENT"),
            "missed": ("BROKEN", "BROKEN_OR_DELAYED_COMMITMENT"),
            "not_due_yet": ("PENDING", "ACTIVE_COMMITMENT"),
        }
        assert promises["kept_late"]["summary"] == "Commitment (PENDING): kept_late"
        assert "OVERDUE" in promises["broken_late"]["metric_detail"]

        rows, promises = retrieve(conn, project, LATE)
        assert {"proof_late", "made_late"} <= {name_of[r["event_id"]] for r in rows}
        assert {name: r["event_type"] for name, r in promises.items()} == {
            "kept_early": "KEPT", "kept_late": "KEPT", "broken_late": "BROKEN", "delayed_late": "DELAYED",
            "missed": "BROKEN", "not_due_yet": "BROKEN", "made_late": "PENDING",
        }, "with the date past every event, the stored statuses come through; cancelled stays out"
    finally:
        conn.rollback()
        conn.close()


def test_stats_respect_reference_date():
    """Message count, token-savings estimate, topic tags and the per-source table, for investigate() and ask()."""
    conn = connect()
    seen = {}

    def llm(system, user):
        seen["prompt"], seen["head"] = system + user, system + user.split("\nEVIDENCE\n")[0] + "\nEVIDENCE\n"
        empty = investigator.RootCause(main_cause="", summary="s", contributing_factors=[], communication_gaps=[], citations=[])
        return investigator.Report(ruled_out=[], current_state=[], root_cause=empty, causal_timeline=[],
                                   evidence_citations=[], issues=[], next_actions=[], missing_information=[]), {}

    fakes = {"embed": lambda texts, model, **options: [[0.1] * MODELS[model][1]], "call_llm": llm,
             "cached_vocabulary": lambda code, tags, model: seen.update(vocabulary=tags) or {},
             "answer_question": lambda rows, question, day: seen.update(day=day) or {}}
    real = {name: getattr(investigator, name) for name in fakes}
    try:
        project, events = seed(conn)
        code, = conn.execute("SELECT project_code FROM projects WHERE id = %s", (project,)).fetchone()
        conn.commit = lambda: None  # investigate() commits; this test must leave nothing behind
        for name, fake in fakes.items():
            setattr(investigator, name, fake)

        result = investigator.investigate(conn, code, "where is it?", "2030-01-10")
        known = len(events) - 2  # proof_late and made_late come later
        assert result["total_events_in_project"] == known, result["total_events_in_project"]
        assert result["filtered_events_count"] <= known
        assert seen["vocabulary"] == ["early_tag", "past_tag"], seen["vocabulary"]
        chars, = conn.execute("SELECT sum(length(raw_content) + 50) FROM events WHERE project_id = %s "
                              "AND occurred_at <= '2030-01-10T23:59:59+07:00'", (project,)).fetchone()
        assert result["report"]["meta"]["token_savings_pct"] == round(
            100 * (1 - len(seen["prompt"]) / (len(seen["head"]) + chars)), 1)
        assert sum(c["total"] for c in app.stored_report(conn, code)["channels"]) == known

        investigator.ask(conn, code, "who?")  # as of the newest message, like the pages: never the machine clock
        assert seen["day"] == "2030-02-02", seen["day"]
        assert seen["vocabulary"] == ["early_tag", "late_tag", "past_tag"], seen["vocabulary"]
    finally:
        for name, value in real.items():
            setattr(investigator, name, value)
        conn.rollback()
        conn.close()


def test_standby_embedding_model_takes_over_whole():
    """The second model is used only when the first cannot be, and only on its own column."""
    conn = connect()
    standby = list(MODELS)[1]

    def fake(texts, model, **options):
        if model == PRIMARY:
            raise ModelError("HTTP 503")
        return [[0.1] * MODELS[model][1]]

    real = investigator.embed, investigator.cached_vocabulary
    investigator.embed, investigator.cached_vocabulary = fake, lambda code, tags, model: {}
    try:
        project, _ = seed(conn)
        try:
            investigator.retrieve(conn, "P", project, "q", LATE, [])
        except RuntimeError as err:
            assert "not embedded yet" in str(err) and "HTTP 503" in str(err)
        else:
            raise AssertionError("a model without vectors for every message must not be searched")
        conn.execute("UPDATE events SET embedding_gemini = %s::vector WHERE project_id = %s",
                     (to_pg([0.1] * MODELS[standby][1]), project))
        rows, search = investigator.retrieve(conn, "P", project, "q", LATE, [])
        assert search["model"] == standby and search["failed"] == [{"model": PRIMARY, "error": "HTTP 503"}]
        assert any(r["finding_type"] == "EVIDENCE_MATCH" for r in rows)
    finally:
        investigator.embed, investigator.cached_vocabulary = real
        conn.rollback()
        conn.close()


if __name__ == "__main__":
    for name, check in list(globals().items()):
        if name.startswith("test_"):
            check()
            print(f"ok {name}")
