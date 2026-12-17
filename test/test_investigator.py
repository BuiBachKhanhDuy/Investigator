"""Offline checks for investigator.py: no model or DB calls. python test/test_investigator.py (or pytest)."""
import json
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import investigator  # noqa: E402
from db import LOCAL  # noqa: E402
from investigator import (Report, build_ledger, format_context, guard_report, reference_time,  # noqa: E402
                          is_overdue, open_promises, resolve_aliases, unverified_quotes)


def row(**over):
    return {"event_id": uuid.uuid4(), "occurred_at": datetime(2030, 1, 2, tzinfo=timezone.utc),
            "source_channel": "EMAIL", "event_type": "BLOCKER", "finding_type": "EVIDENCE_MATCH",
            "actor_name": "A", "actor_role": "DEV", "metric_detail": "0.5", "summary": "s",
            "raw_content": "The  job\nfailed.", **over}


def tracker(due, status="PENDING"):
    return row(source_channel="COMMITMENT_TRACKER", event_type=status, metric_detail=f"Due: {due}")


REPORT = {
    "root_cause": {"main_cause": "", "summary": "Job failed [E1].", "contributing_factors": ["late [E2, E3]"],
                   "communication_gaps": [], "citations": ["E1", "E9"]},
    "promises_ledger": [{"description": "d", "promised_by": "A", "due_date": None, "status": "PENDING",
                         "overdue": False, "evidence_ref": "[E2]", "notes": ""}],
    "causal_timeline": [{"occurred_at": "2030-01-02", "event_ref": "E1", "role_in_chain": "root", "summary": "s"}],
    "evidence_citations": [{"event_ref": "E1", "verbatim_quote": "The job failed."}],
    "ruled_out": [], "current_state": [], "issues": [], "next_actions": [], "missing_information": [],
}


def test_format_context():
    first = row()
    made = datetime(2029, 12, 30, tzinfo=timezone.utc)
    rows = [first, {**tracker("2030-01-05"), "promised_at": made}, tracker("N/A", "KEPT"), row(event_id=first["event_id"], actor_name=None)]
    gap = row(event_id=first["event_id"], finding_type="SILENCE_GAP_48H", metric_detail="Silent gap of 50.0h")
    lone = tracker("2030-01-05")  # its message is not retrieved on its own, so it must carry the text itself
    rows += [gap, lone]
    text, ids, raws = format_context(rows, "2030-02-01")
    assert list(ids) == list(raws) == ["E1", "E2", "E3", "E4", "E5", "E6"]
    assert ids["E1"] == str(first["event_id"]) == ids["E4"] and raws["E1"] == first["raw_content"]
    blocks = text.split("\n\n")
    assert blocks[0] == "[E1] 2030-01-02 00:00 | EMAIL | BLOCKER | A (DEV)\n" + first["raw_content"]
    assert "status PENDING | promised_at 2029-12-30 | due_date 2030-01-05 | promised_by A (DEV)" in blocks[1]
    assert "due_date none" in blocks[2] and "unknown (DEV)" in blocks[3]
    assert blocks[4].endswith("Silent gap of 50.0h | message: see [E1]") and raws["E5"] == gap["raw_content"]
    assert blocks[5].endswith(lone["raw_content"])
    shared = [first, {**tracker("2030-01-05"), "event_id": first["event_id"]}]
    assert format_context(shared, "2030-02-01")[0].endswith("| message: see [E1]")


def test_build_ledger():
    made = datetime(2029, 12, 30, tzinfo=timezone.utc)
    def commitment(due, status):
        return {**tracker(due, status), "promised_at": made, "summary": f"Commitment ({status}): ship it"}
    rows = [row(), commitment("2030-01-31", "BROKEN"), commitment("2030-02-01", "PENDING"),
            commitment("2030-01-01", "KEPT"), commitment("N/A", "DELAYED"), commitment("2030-01-01", "PENDING")]
    ledger = build_ledger(rows, "2030-02-01")
    assert [p["evidence_ref"] for p in ledger] == ["E2", "E3", "E4", "E5", "E6"]
    assert [p["overdue"] for p in ledger] == [True, False, False, False, True], "due on the reference date is not late"
    assert ledger[0] == {"side": "team", "description": "ship it", "promised_by": "A (DEV)", "promised_at": made.isoformat(),
                         "due_date": "2030-01-31", "status": "BROKEN", "overdue": True, "evidence_ref": "E2"}
    assert ledger[3]["due_date"] is None


def guarded(**over):
    draft = {**{k: REPORT[k] for k in ("root_cause", "causal_timeline", "evidence_citations")}, **over}  # old drafts lack the rest
    return draft


def step(ref, when="1999-01-01"):
    return {"occurred_at": when, "event_ref": ref, "role_in_chain": "r", "summary": f"s [{ref}]"}


def test_guard_removes_unknown_refs():
    cause = {"summary": "A [E1, E9] and B [E7]; see E8.", "contributing_factors": ["f (E1) [E2]"],
             "communication_gaps": ["[E99]"], "citations": ["[E1]", "E9", "E2, E1"]}
    report, changes = guard_report(guarded(root_cause=cause, causal_timeline=[step("E9"), step("[E2]")],
                                           evidence_citations=[{"event_ref": "E9", "verbatim_quote": "x"}]),
                                   [row(), row()])
    assert report["root_cause"] == {"summary": "A [E1] and B; see .", "contributing_factors": ["f (E1) [E2]"],
                                    "communication_gaps": [""], "citations": ["E1", "E2"]}
    assert [s["event_ref"] for s in report["causal_timeline"]] == ["E2"] and report["evidence_citations"] == []
    assert changes["removed_refs"] == ["E7", "E8", "E9", "E99"]
    assert changes["dropped_citations"] == 1 and changes["dropped_steps"] == 1


def test_guard_replaces_misquotes_with_real_text():
    raw = "Hi Sam,\n\nThe export job failed again on Tuesday. We will retry on Friday.\n> The export job passed."
    quotes = ["We will retry on Friday.", "The export job has failed on Tuesday", "", "totally invented words"]
    report, changes = guard_report(
        guarded(evidence_citations=[{"event_ref": "E1", "verbatim_quote": q} for q in quotes]), [row(raw_content=raw)])
    saved = [c["verbatim_quote"] for c in report["evidence_citations"]]
    assert saved[0] == quotes[0] and saved[1] == "The export job failed again on Tuesday."
    assert all(q and q in raw and not q.startswith(">") and "passed" not in q for q in saved), saved
    assert [f["model_quote"] for f in changes["quote_fallbacks"]] == quotes[1:] and changes["model_quotes"] == 4
    assert unverified_quotes(report, {"E1": raw}) == []


def test_guard_dates_notes_from_the_record():
    rows = [row(occurred_at=datetime(2030, 1, 5, 1, tzinfo=LOCAL)), row(), tracker("2030-01-05")]
    note = lambda ref, text: {"event_ref": ref, "text": text}
    report, log = guard_report(guarded(ruled_out=[note("[E1]", "B tested the fix [E1]."), note("E2", "A built it as agreed."),
                                                  note("E9", "Unknown message."), note("E3", "Promise record.")]), rows)
    assert report["ruled_out"] == ["2 Jan 2030: A built it as agreed [E2].", "5 Jan 2030: B tested the fix [E1]."], report["ruled_out"]
    assert log["dropped_notes"] == 2 and report["current_state"] == []


def test_guard_corrects_an_impossible_year():
    cause = {"summary": "Due 2029-01-05, told on 5 January 2029 [E1].", "contributing_factors": ["2029 units shipped"],
             "communication_gaps": [], "citations": []}
    one_year = guard_report(guarded(root_cause=cause), [row()])[0]["root_cause"]
    assert one_year["summary"] == "Due 2030-01-05, told on 5 January 2030 [E1]." and one_year["contributing_factors"] == ["2029 units shipped"]
    quoted = guard_report(guarded(root_cause=cause), [row(raw_content="Signed in 2029.")])[0]["root_cause"]
    assert quoted["summary"] == cause["summary"], "a year the messages mention is kept"
    two_years = guard_report(guarded(root_cause=cause), [row(), row(occurred_at=datetime(2031, 1, 2, tzinfo=timezone.utc))])[0]
    assert two_years["root_cause"]["summary"] == cause["summary"], "which year is meant would be a guess"


def test_guard_timeline():
    def at(day):
        return datetime(2030, 1, day, tzinfo=timezone.utc)
    rows = [row(occurred_at=at(k)) for k in range(1, 21)]
    rows.append({**tracker("2030-03-01"), "event_id": rows[0]["event_id"], "promised_at": at(1)})  # E21 repeats E1
    cause = {"summary": "late cause [E20]", "contributing_factors": [], "communication_gaps": [], "citations": []}
    steps = [step(f"E{k}") for k in (21, 1, *range(19, 1, -1), 20)]
    report, changes = guard_report(guarded(root_cause=cause, causal_timeline=steps, evidence_citations=[]), rows)
    timeline = report["causal_timeline"]
    assert len(timeline) == 12 and changes["duplicate_steps"] == 1 and changes["capped_steps"] == 8
    assert [s["occurred_at"] for s in timeline] == sorted(s["occurred_at"] for s in timeline)
    assert timeline[0]["occurred_at"] == at(1).isoformat(), "dated by the database, not the model or the due date"
    assert "E20" in [s["event_ref"] for s in timeline], "an event the root cause cites was cut"


def test_guard_marks_commitment_steps_with_the_record():
    promise = {**tracker("2030-01-08", "BROKEN"), "actor_name": "Jason", "summary": "Commitment (BROKEN): send plan",
               "promised_at": datetime(2030, 1, 7, tzinfo=timezone.utc)}
    report, _ = guard_report(guarded(causal_timeline=[step("E1")], evidence_citations=[]), [promise])
    assert report["causal_timeline"][0]["summary"] == step("E1")["summary"] + " (promise made this day by Jason; due 2030-01-08; BROKEN)"
    assert report["causal_timeline"][0]["occurred_at"].startswith("2030-01-07")


def test_guard_does_not_date_a_miss_on_the_day_of_the_promise():
    def told(status, said, role="cause"):
        promise = {**tracker("2030-01-08", status), "actor_name": "Jason", "summary": f"Commitment ({status}): send plan",
                   "promised_at": datetime(2030, 1, 7, tzinfo=timezone.utc)}
        report, log = guard_report(guarded(causal_timeline=[{**step("E1"), "summary": said, "role_in_chain": role}],
                                           evidence_citations=[]), [promise])
        saved = report["causal_timeline"][0]
        return saved["role_in_chain"], saved["summary"].split(" (promise")[0], log["redated_steps"]
    fixed = ("Promise made", "Jason promised: send plan", 1)
    assert told("BROKEN", "Jason failed to send the plan by the due date.") == fixed
    assert told("DELAYED", "Jason agreed to send the plan.", "Broken Commitment") == fixed
    assert told("BROKEN", "Jason agreed to send the plan.") == ("cause", "Jason agreed to send the plan.", 0)
    assert told("PENDING", "Jason said 4 January was missed.")[2] == 0, "the message can report an earlier miss"


def test_open_promises():
    promise = lambda due, **o: {"due_date": due, "status": "PENDING", "overdue": False, "side": "team", **o}
    ledger = [promise("2030-02-01"), promise("2030-01-01"), promise(None), promise("2030-01-02", side="client"),
              promise("2030-01-03", status="BROKEN"), promise("2029-01-01", overdue=True)]
    assert [p["due_date"] for p in open_promises(ledger)] == ["2030-01-01", "2030-02-01"]
    assert not is_overdue("CANCELLED", "2029-01-01", "2030-01-01") and is_overdue("DELAYED", "2029-01-01", "2030-01-01")


def test_guard_issues():
    rows = [row(), row(raw_content="Dana will fix it."), row()]
    issue = lambda **o: {"description": "login broken [E1, E9]", "status": "Open", "first_reported_ref": "E1",
                         "latest_update_ref": "E2", "owner": "Dana", **o}
    draft = guarded(issues=[issue(), issue(owner="Mallory"), issue(first_reported_ref="E9")],
                    next_actions=["call [E3] [E9]"])
    report, changes = guard_report(draft, rows)
    first, second = report["issues"]
    assert first["owner"] == "Dana" and first["description"] == "login broken [E1]"  # named in the text of E2
    assert second["owner"] is None and changes["dropped_owners"] == 1  # never inferred
    assert changes["dropped_issues"] == 1, "an issue with no real first report is dropped"
    assert first["event_ref"] == "E1" and first["latest_ref"] == "E2" and first["first_reported_at"]
    assert report["next_actions"] == ["call [E3]"]
    report, changes = guard_report(guarded(issues=[issue(status="Resolved")]), rows)
    assert report["issues"][0]["status"] == "Unverified" and changes["bad_status"] == 1, "not an allowed value"


def test_answer_question():
    rows = [row(), row(raw_content="Dana will fix it.")]
    assert "does not show" in investigator.answer_question([], "q", "2030-01-05")["answer"]
    reply = {"answer": "Dana owns it [E2, E9].", "evidence_citations": [{"event_ref": "E2", "verbatim_quote": "Dana will fix"}]}
    real = investigator.chat
    investigator.chat = lambda *a: {"message": {"content": json.dumps(reply)}}
    try:
        out = investigator.answer_question(rows, "who?", "2030-01-05")
    finally:
        investigator.chat = real
    assert out["answer"] == "Dana owns it [E2]." and list(out["alias_map"]) == ["E2"], "unknown E9 removed"
    assert out["evidence_citations"][0]["verbatim_quote"] == "Dana will fix", "a real excerpt is kept as is"
    assert out["unverified_quotes"] == []


def test_draft_reply():
    report = {"root_cause": {"summary": "Daniel Nguyen told Sarah all was green [E1, E2]. Mark left. Linda is the "
                                         "interim owner. No item establishes fault or intent. No item shows that Mark deleted it [E4].",
                             "contributing_factors": ["Late (E3)"], "communication_gaps": ["No evidence shows the estimate being shared"]},
              "causal_timeline": [{"occurred_at": "2026-12-01T10:00:00+00:00", "summary": "Daniel wrote that 4 December held."}]}
    promises = [{"description": "ask Linda for the UAT build", "due_date": "2026-12-11", "overdue": False},
                {"description": "Release the fallback", "due_date": "2026-12-09", "overdue": True}]
    sent = {}

    def chat(system, user, schema):
        sent["user"] = user
        return {"message": {"content": json.dumps({"explanation": "Daniel was late [E1]. On 1 December we said 4 December held. "
                                                                  "It will be ready on 18 December. It was not sent to the client."})}, "failed": []}
    real, investigator.chat = investigator.chat, chat
    try:
        text = investigator.draft_reply(report, "Did Mark delete it? Who is accountable?", "Finora", ["Daniel Nguyen", "Linda Ho", "Mark Pham"], promises)["text"]
    finally:
        investigator.chat = real
    assert "Daniel" not in sent["user"] and "E1" not in sent["user"] and "E3" not in sent["user"], "internal names and refs never reach the model"
    assert "Sarah" in sent["user"] and "Mark left" in sent["user"], "the client's people, and a name the client used, stay"
    assert "owner" not in sent["user"] and "fault" not in sent["user"], "who is to blame is left to a person"
    assert "we have no record that Mark deleted it." in sent["user"] and "we have no record of the estimate" in sent["user"]
    assert "It was not sent to you.\n\nYou asked who is accountable: [to confirm" in text, text
    assert text.startswith("Dear Finora team,") and text.endswith("[Your name]")
    assert "a team member was late. On 1 December we said 4 December held. It will be ready on [check this date]." in text, text
    assert "- Ask a team member for the UAT build: by 11 December 2026\n- Release the fallback: [new date to be confirmed]\n- [Add any" in text, text


def test_mentioned_dates():
    said = "Due 4 December, moved to Dec 11; kickoff 2026-10-27; review 5 January; not 31 November or Mark 5."
    assert investigator.mentioned_dates(said, "2026-12-07") == [
        ("4 December", False), ("Dec 11", True), ("2026-10-27", False), ("5 January", True)]


def test_written_later():
    complaint = ("Formal escalation. UAT was due on 4 December, a revised timeline was promised and never arrived, "
                 "9 December was missed, and we were told 'all green' on 1 December.")
    assert investigator.written_later(complaint, "2026-11-26") == ["9 December", "1 December"]
    assert investigator.written_later(complaint, "2026-12-07") == ["9 December"]
    assert investigator.written_later(complaint, "2026-12-10") == []
    assert investigator.written_later("The 27 November demo didn’t happen.", "2026-11-20") == ["27 November"]
    # a complaint written on the reference date may name a deadline ahead: it keeps its text
    assert investigator.written_later("The build was missed, we need it by 14 December.", "2026-12-10") == []


def test_complaint_written_later_is_withheld():
    seen = []
    draft = Report.model_validate({
        "root_cause": {"main_cause": "The disk was full [E1].", "summary": "The job failed [E1].", "contributing_factors": [], "communication_gaps": [],
                       "citations": ["E1"]},
        "ruled_out": [], "current_state": [], "causal_timeline": [], "evidence_citations": [], "issues": [],
        "next_actions": [], "missing_information": []})
    conn, restore = patched([row()], [], llm=lambda system, user: (seen.append(user) or draft, {}))
    try:
        later = investigator.investigate(conn, "P", "4 January was missed.", "2030-01-03")["report"]
        investigator.investigate(conn, "P", "4 January was missed.", "2030-01-05")
    finally:
        restore()
    assert "missed" not in seen[0] and investigator.STANDING_QUESTION in seen[0]
    assert "COMPLAINT\n4 January was missed." in seen[1], "on a later reference date the model sees the complaint"
    summary = later["root_cause"]["summary"]
    assert summary.startswith("The complaint describes 4 January, after the reference date 2030-01-03")
    assert summary.endswith("The disk was full [E1]. The job failed [E1].")


def test_reference_time():
    assert reference_time("2030-02-01") == ("2030-02-01", "2030-02-01T23:59:59+07:00")
    assert reference_time("2030-02-01T08:30:00Z") == ("2030-02-01", "2030-02-01T15:30:00+07:00")
    assert reference_time("2030-02-01T08:30:00")[1] == "2030-02-01T08:30:00+07:00", "no zone means Vietnam time"
    assert reference_time("2030-02-01T18:30:00Z")[0] == "2030-02-02", "already the next day in Vietnam"
    assert reference_time(None)[0] == datetime.now(LOCAL).date().isoformat()
    for bad in ("01/02/2030", "2030-13-01", "soon"):
        try:
            reference_time(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")


def test_project_without_evidence():
    """No events at all: a report is still saved, and no model is asked to invent one."""
    saved = []

    class Conn:
        def execute(self, sql, params=()):
            saved.append((sql, params))
            value = 0 if "count(*)" in sql else "id"
            rows = [] if ("unnest" in sql or "id = ANY" in sql) else [(value,)]
            return type("C", (), {"fetchone": lambda _: rows[0], "__iter__": lambda _: iter(rows),
                                  "fetchall": lambda _: rows})()

        def commit(self):
            pass

    class Cursor:
        description = []

        def __init__(self, conn):
            pass

        def execute(self, sql, params):
            pass

        def fetchall(self):
            return []

    names = ("RawCursor", "embed", "cached_vocabulary", "call_llm")
    real = [getattr(investigator, n) for n in names]
    investigator.RawCursor, investigator.embed = Cursor, lambda *a, **options: [[0.0]]
    investigator.cached_vocabulary, investigator.call_llm = lambda *a: {}, None
    try:
        result = investigator.investigate(Conn(), "EMPTY", "where is it?")
    finally:
        for name, value in zip(names, real):
            setattr(investigator, name, value)
    report = result["report"]
    assert result["filtered_events_count"] == 0 and report["promises_ledger"] == report["causal_timeline"] == []
    assert "No evidence" in report["root_cause"]["summary"] and "INSERT INTO escalations" in saved[-1][0]


def fake_world(rows, saved):
    """A connection, cursor and model stand-in around fixed retrieved rows: investigate() and ask() run without services."""
    class Conn:
        def execute(self, sql, params=()):
            saved.append(sql)
            if "INSERT INTO escalations" in sql:
                out = [("esc-1",)]
            elif "unnest" in sql:
                out = []
            elif "IS NULL" in sql:  # messages still to embed
                out = [(0,)]
            elif "max(occurred_at)" in sql:
                out = [(max(r["occurred_at"] for r in rows),)]
            elif "count(*)" in sql:
                out = [(len(rows),)]
            elif "sum(length" in sql:
                out = [(1000,)]
            elif "FROM events WHERE id = ANY" in sql:
                out = [(r["event_id"], r["occurred_at"]) for r in rows]
            else:
                out = [(1,)]
            return type("C", (), {"fetchone": lambda _: out[0], "__iter__": lambda _: iter(out),
                                  "fetchall": lambda _: out})()

        def commit(self):
            pass

    class Cursor:
        def __init__(self, conn):
            self.description = [type("D", (), {"name": k})() for k in rows[0]]

        def execute(self, sql, params):
            pass

        def fetchall(self):
            return [tuple(r.values()) for r in rows]

    return Conn(), Cursor


def patched(rows, saved, llm=None, chat=None):
    conn, cursor = fake_world(rows, saved)
    names = ("RawCursor", "embed", "cached_vocabulary", "extract_tags", "call_llm", "chat")
    real = [getattr(investigator, n) for n in names]
    fakes = (cursor, lambda *a, **options: [[0.0]], lambda *a: {}, lambda *a: [], llm, chat)
    for name, fake in zip(names, fakes):
        if fake is not None:
            setattr(investigator, name, fake)
    return conn, lambda: [setattr(investigator, n, v) for n, v in zip(names, real)]


def test_kept_commitment_text_is_not_a_reference():
    """A stored commitment such as "Fix error E500" must not fail the run; refs in issue text must be mapped."""
    made = datetime(2029, 12, 30, tzinfo=timezone.utc)
    kept = {**tracker("2030-01-05", "KEPT"), "promised_at": made, "summary": "Commitment (KEPT): Fix error E500 on login"}
    rows = [row(), kept, row(raw_content="Still blocked.")]
    draft = Report.model_validate({
        "root_cause": {"main_cause": "", "summary": "Late [E1].", "contributing_factors": [], "communication_gaps": [], "citations": ["E1"]},
        "ruled_out": [], "current_state": [], "causal_timeline": [], "evidence_citations": [], "next_actions": [],
        "missing_information": [], "issues": [{"description": "blocked again [E3]", "status": "Open", "first_reported_ref": "E1",
                    "latest_update_ref": "E1", "owner": None}]})
    saved = []
    conn, restore = patched(rows, saved, llm=lambda system, user: (draft, {"prompt_tokens": 1, "output_tokens": 1}))
    try:
        result = investigator.investigate(conn, "P", "where is it?", "2030-02-01")
    finally:
        restore()
    report = result["report"]
    assert "INSERT INTO escalations" in saved[-1] and result["unmapped_refs"] == []
    assert report["delivered"] == ["Fix error E500 on login (promised by A (DEV), due 2030-01-05) [E2]"]
    assert "E3" in report["alias_map"], "a ref inside an issue description was not mapped"
    assert "E2" in report["alias_map"] and "E500" not in report["alias_map"]


def test_ask_retrieves_and_answers():
    rows = [row(), row(raw_content="Dana will fix it.")]
    reply = {"answer": "Dana owns it [E2].", "evidence_citations": [{"event_ref": "E2", "verbatim_quote": "Dana will fix it."}]}
    asked = []
    conn, restore = patched(rows, [], chat=lambda *a: asked.append(a[1]) or {"message": {"content": json.dumps(reply)}})
    try:
        out = investigator.ask(conn, "P", "who owns it?")
    finally:
        restore()
    assert out["answer"] == "Dana owns it [E2]." and out["context_items"] == 2 and out["question"] == "who owns it?"
    assert out["alias_map"] == {"E2": str(rows[1]["event_id"])} and out["unverified_quotes"] == []
    newest = max(r["occurred_at"] for r in rows).date()
    assert newest != datetime.now(timezone.utc).date()
    assert asked[0].startswith(f"REFERENCE DATE: {newest}\n"), "judged on the newest message's day, not on today"


def test_schema():
    Report.model_validate(REPORT)
    assert "promises_ledger" not in Report.model_json_schema()["properties"], "the model must not write the ledger"
    bad = {**REPORT, "causal_timeline": [{"event_ref": "E1"}]}
    for broken in (bad, {k: v for k, v in REPORT.items() if k != "causal_timeline"}):
        try:
            Report.model_validate(broken)
        except ValidationError:
            continue
        raise AssertionError("invalid report accepted")


def test_resolve_aliases():
    ids = {"E1": "id-1", "E2": "id-2", "E3": "id-3"}
    report, unmapped = resolve_aliases(REPORT, ids)
    assert report["causal_timeline"][0]["event_id"] == "id-1"
    assert report["causal_timeline"][0]["event_ref"] == "E1"
    assert report["promises_ledger"][0]["event_id"] == "id-2"
    assert report["alias_map"] == ids and unmapped == ["E9"]
    assert "event_id" not in REPORT["causal_timeline"][0], "input mutated"
    for ref in ("E1, E2", "none", "E7"):
        step = {**REPORT["causal_timeline"][0], "event_ref": ref}
        report, unmapped = resolve_aliases({**REPORT, "causal_timeline": [step]}, ids)
        assert report["causal_timeline"][0]["event_id"] is None
        assert ref in unmapped, (ref, unmapped)


def test_resolve_aliases_description_rules():
    ids = {"E1": "id-1", "E2": "id-2", "E3": "id-3"}
    report = {"promises_ledger": [{"description": "Fix error E500", "evidence_ref": "E2"}],
              "issues": [{"description": "blocked again [E3]", "event_ref": "E1"}], "evidence_citations": []}
    resolved, unmapped = resolve_aliases(report, ids)
    assert unmapped == [] and list(resolved["alias_map"]) == ["E1", "E2", "E3"]


def test_unverified_quotes():
    raws = {"E1": "The  job\nfailed."}
    assert unverified_quotes(REPORT, raws) == []
    for quote in ("The job passed.", ""):
        assert unverified_quotes({"evidence_citations": [{"event_ref": "E1", "verbatim_quote": quote}]}, raws) == ["E1"]


def test_cached_vocabulary():
    calls = []
    real = investigator.embed_vocabulary, investigator.VOCAB_CACHE
    with tempfile.TemporaryDirectory() as folder:
        investigator.embed_vocabulary = lambda tags, *a: calls.append(tags) or {t: [1.0] for t in tags}
        investigator.VOCAB_CACHE = Path(folder) / "cache"
        try:
            first = investigator.cached_vocabulary("P", ["b", "a"])
            assert investigator.cached_vocabulary("P", ["a", "b"]) == first == {"a": [1.0], "b": [1.0]}
            assert len(calls) == 1, "same tags embedded twice"
            investigator.cached_vocabulary("P", ["a", "b", "c"])
            investigator.cached_vocabulary("Q", ["a", "b"])
            assert len(calls) == 3
            investigator.cached_vocabulary("P", ["a", "b"], "gemini-embedding-2")
            assert len(calls) == 4, "another embedding model must not reuse these vectors"
        finally:
            investigator.embed_vocabulary, investigator.VOCAB_CACHE = real


if __name__ == "__main__":
    for name, check in list(globals().items()):
        if name.startswith("test_"):
            check()
            print(f"ok {name}")
