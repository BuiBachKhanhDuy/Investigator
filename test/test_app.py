"""Checks for app.py. Reads the saved reports; no model calls; the one DB write is rolled back.
python test/test_app.py (or pytest)."""
import contextlib
import http.client
import json
import sys
import threading
import uuid
from datetime import date
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
from db import connect, end_of_day, local_day  # noqa: E402

QUESTION = {"project_code": "INV-001", "question": "Who promised it?"}


@contextlib.contextmanager
def server(hosted=False):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
    if hosted:  # what HOST=0.0.0.0 looks like to the handler, without opening this computer to the network
        httpd.server_address = ("0.0.0.0", httpd.server_port)
    app.Handler.log_message = lambda *a: None
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def call(path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=30)
        data = body if body is None or isinstance(body, str) else json.dumps(body)
        sent = {"Content-Type": "application/json", **(headers or {})}
        conn.request("GET" if body is None else "POST", path, data, sent)
        response = conn.getresponse()
        text = response.read().decode()
        conn.close()
        kind = response.getheader("Content-Type", "")
        return response.status, json.loads(text) if kind.startswith("application/json") else text

    call.port = httpd.server_port  # for tests that need a real browser
    try:
        yield call
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_hosted_app_is_open():
    with server(hosted=True) as call:
        for path in ("/", "/api/projects", "/api/reports/INV-001"):
            assert call(path, None, {"Host": "demo.example.com"})[0] == 200, path
    with server() as call:
        assert call("/api/projects", None, {"Host": "demo.example.com"})[0] == 403, "run locally, only local names work"


def counts():
    with connect() as conn:
        return [conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("events", "commitments", "escalations")]


def test_ai_cited():
    report = {"root_cause": {"summary": "Late [E1], told late [E1, E2]."}, "causal_timeline": [{"event_ref": "E3", "summary": "x"}],
              "evidence_citations": [{"event_ref": "E4", "verbatim_quote": "error E5 again"}], "next_actions": ["call [E9]"],
              "promises_ledger": [{"evidence_ref": "E6"}], "delivered": ["shipped [E6]"],
              "alias_map": {"E1": "a", "E2": "a", "E3": "b", "E4": "c", "E5": "d", "E6": "ledger only"}}
    assert app.ai_cited(report) == ["a", "b", "c"], "one message counts once; ledger refs, quoted text and unknown refs do not"
    assert app.ai_cited({}) == []


def test_every_message_given_is_cited_or_listed():
    """The reviewer's list must hold every message the AI's text left out, also those the promise ledger points at."""
    with connect() as conn:
        for code in app.SCENARIOS:
            given, = conn.execute("SELECT investigation_report->'retrieved' FROM escalations e JOIN projects p ON p.id = e.project_id "
                                  "WHERE project_code = %s AND investigation_report IS NOT NULL ORDER BY e.created_at DESC LIMIT 1",
                                  (code,)).fetchone()
            data = app.stored_report(conn, code)
            cited, left = data["report"]["ai_cited"], [e["id"] for e in data["unused"]]
            assert cited and sorted(cited + left) == sorted(given), code


def test_page_reports_and_evidence():
    with server() as call:
        status, page = call("/")
        assert status == 200 and "<title>The Investigator</title>" in page
        status, scenarios = call("/api/scenarios")
        assert status == 200 and [s["project_code"] for s in scenarios] == list(app.SCENARIOS)
        assert all(len(s["client_vocabulary_variants"]) == 2 for s in scenarios)
        for code in app.SCENARIOS:
            status, data = call("/api/reports/" + code)
            assert status == 200, (code, data)
            report = data["report"]
            assert report["root_cause"]["summary"] and report["causal_timeline"] and report["promises_ledger"]
            assert set(data["events"]) == set(report["alias_map"].values())
            for alias, event_id in report["alias_map"].items():
                status, event = call("/api/events/" + event_id)
                assert status == 200 and event["raw_content"] and event["source_channel"], (code, alias, event)
                assert event["cause"] is None or isinstance(event["cause"]["agreed"], bool), event["cause"]
        assert call("/api/reports/NOPE")[0] == 404
        assert call("/api/events/" + str(uuid.uuid4()))[0] == 404
        assert call("/api/events/1'%20OR%201=1")[0] == 400
        assert call("/../db.py")[0] == 404


def test_project_views():
    from datetime import date, timedelta
    now, past = date(2026, 12, 10), date(2026, 12, 7)
    assert app.brief_status("PENDING", now, False, now) == "Pending", "due on the day itself is not late"
    assert app.brief_status("BROKEN", None, False, now) == "Broken"  # no date: not overdue
    assert app.brief_status("BROKEN", past, False, now) == "Overdue"
    assert app.brief_status("PENDING", past, False, now) == "Overdue"  # a passed deadline is never Completed
    assert app.brief_status("KEPT", past, False, now) == "Unverified"
    assert app.brief_status("KEPT", past, True, now) == "Completed"
    assert app.brief_status("PENDING", now + timedelta(days=1), False, now) == "Pending"
    with server() as call:
        status, projects = call("/api/projects?q=finora")
        assert status == 200 and [p["project_code"] for p in projects] == ["INV-001"]
        assert call("/api/projects?status=NOPE")[1] == []
        status, view = call("/api/projects/INV-001/overview")
        assert status == 200 and view["metrics"]["signal_events"] < view["metrics"]["total_events"]
        status, rows = call("/api/projects/INV-001/commitments")
        assert status == 200 and len(rows) == view["metrics"]["total_commitments"]
        # the overview and the report must count the same overdue promises
        ledger = call("/api/reports/INV-001")[1]["report"]["promises_ledger"]
        assert view["metrics"]["overdue_commitments"] == sum(p["overdue"] and p["side"] == "team" for p in ledger)
        status, tl = call("/api/projects/INV-001/timeline?channel=EMAIL")
        times = [e["occurred_at"] for e in tl["events"]]
        assert status == 200 and tl["total"] and times == sorted(times)
        assert {e["source_channel"] for e in tl["events"]} == {"EMAIL"}
        status, found = call("/api/projects/INV-001/issues")
        assert status == 200 and found["investigated"] and isinstance(found["issues"], list)
        flow = call("/api/reports/INV-001")[1]
        ready = flow["workflow"].get("approved_at") and not flow["gate"]["stale"]
        assert call("/api/reports/INV-001/export")[0] == (200 if ready else 409), "a draft is not exported"
        assert call("/api/reports/NOPE/export")[0] == 404
        status, channels = call("/api/projects/INV-001/sources")
        assert status == 200 and sum(c["total"] for c in channels) == view["metrics"]["total_events"]
        assert all(c["kept"] == c["total"] - c["noise"] for c in channels)
        assert call("/api/projects/NOPE/overview")[0] == 404
        assert call("/api/projects/INV-001/timeline?page=x")[0] == 400


def test_post_guards():
    before = counts()
    with server() as call:
        assert call("/api/ask", "{not json")[0] == 400
        assert call("/api/ask", "[1]")[0] == 400
        assert call("/api/ask", QUESTION, {"Content-Type": "text/plain"})[0] == 415
        assert call("/api/ask", QUESTION, {"Host": "evil.example"})[0] == 403
        assert call("/api/ask", {**QUESTION, "question": "x" * app.MAX_BODY})[0] == 413
        assert call("/api/ask", {**QUESTION, "question": 7})[0] == 400
        assert call("/api/ask", {**QUESTION, "question": "x\x00"})[0] == 400
        assert call("/api/investigate", {"project_code": "INV-001", "complaint_text": ""})[0] == 400
        assert call("/api/ingest", QUESTION)[0] == 404  # messages only enter through ingest.py
    assert counts() == before


def test_times_are_vietnam_time():
    with connect() as conn:
        conn.execute("SET TIME ZONE 'UTC'")  # as a hosted database does
        at, = conn.execute("SELECT '2026-12-05 02:00:00+00'::timestamptz").fetchone()
        late, = conn.execute("SELECT '2026-12-04 18:30:00+00'::timestamptz").fetchone()
    assert at.isoformat() == "2026-12-05T09:00:00+07:00"
    assert late.date() == date(2026, 12, 5) and end_of_day(date(2026, 12, 5)).isoformat() == "2026-12-05T23:59:00+07:00"
    assert local_day("2026-12-04T18:30:00+00:00") == local_day("2026-12-05") == "2026-12-05"


def test_workflow_rolled_back():
    class NoCommit:
        def __init__(self, conn):
            self.execute = conn.execute

        def commit(self):
            pass

    conn = connect()
    try:
        case = app.stored_report(conn, "INV-001")
        conn.execute("UPDATE escalations SET status = 'INVESTIGATING', "
                     "investigation_report = investigation_report - 'workflow' WHERE id = %s", (case["id"],))

        def step(action, **extra):
            try:
                return app.update_workflow(NoCommit(conn), {"id": case["id"], "action": action, **extra})
            except app.HttpError as err:
                return err.status

        assert step("assign", owner="Daniel Nguyen") == 409  # not checked by a human yet
        assert step("resolve") == 409
        ok = {"reviewer": "Tester", "checks": list(app.CHECKS)}
        conn.execute("UPDATE commitments SET review = NULL")
        assert step("approve", **ok) == 409  # its promises are not checked yet
        assert step("reopen") == 409  # nothing approved yet
        ai_gaps = app.stored_report(conn, "INV-001")["report"]["root_cause"]["communication_gaps"]  # no person's edit after the reset above
        assert step("edit", reviewer="Tester", summary="Corrected.")["workflow"]["edit"]
        assert app.stored_report(conn, "INV-001")["report"]["root_cause"]["summary"] == "Corrected."
        assert app.stored_report(conn, "INV-001")["report"]["root_cause"]["communication_gaps"] == ai_gaps, "no gaps sent: the AI's stay"
        alias = next(iter(case["report"]["alias_map"]))  # the saved report may already carry a person's edit; refs are the same
        fixed = step("edit", reviewer="Tester", summary="Corrected.", gaps=[f" Told late [{alias}] ", "", "No update sent."])
        assert fixed["workflow"]["edit"]["gaps"] == [f"Told late [{alias}]", "No update sent."]
        assert app.stored_report(conn, "INV-001")["report"]["root_cause"]["communication_gaps"] == fixed["workflow"]["edit"]["gaps"]
        assert step("edit", reviewer="Tester", summary="Corrected.", gaps=[])["workflow"]["edit"]["gaps"] == [], "none is allowed"
        assert step("edit", reviewer="Tester", summary="Corrected.", gaps=["see [E9999]"]) == 400, "a source the report lacks"
        assert step("edit", reviewer="Tester", summary="See E9999.") == 400
        step("edit", reviewer="Tester", summary="Corrected.", ruled_out=[f"Not the cause [{alias}]"])
        shown = app.stored_report(conn, "INV-001")["report"]
        assert shown["ruled_out"] == [f"Not the cause [{alias}]"] and shown["root_cause"]["communication_gaps"] == ai_gaps
        assert shown.get("current_state") == case["report"].get("current_state"), "a list that was not sent stays the AI's"
        assert step("edit", reviewer="Tester", summary="Corrected.", current_state=["see [E9999]"]) == 400
        assert step("edit", reviewer="Tester", summary="Corrected.", gaps="one text") == 400
        assert step("edit", reviewer="Tester", summary="Corrected.", gaps=["x"] * 9) == 400
        # a person, unlike the AI, may mark an issue resolved; every page then counts it so
        by_ai, = conn.execute("SELECT investigation_report->'issues' FROM escalations WHERE id = %s", (case["id"],)).fetchone()
        unchanged = [i["status"] for i in by_ai]
        assert unchanged and "Resolved" not in unchanged
        assert "issues" not in step("edit", reviewer="Tester", summary="Corrected.", issues=unchanged)["workflow"]["edit"]
        for bad in (["Resolved"] * (len(by_ai) + 1), ["Done"] * len(by_ai), [{}] * len(by_ai), "Resolved", []):
            assert step("edit", reviewer="Tester", summary="Corrected.", issues=bad) == 400, bad
        mixed = [*unchanged[:-1], "Resolved"]
        assert step("edit", reviewer="Tester", summary="Corrected.", issues=mixed)["workflow"]["edit"]["issues"] == mixed
        assert [i["status"] for i in app.stored_report(conn, "INV-001")["report"]["issues"]] == mixed
        assert [i["status"] for i in app.issues(conn, "INV-001")["issues"]] == mixed
        listed = next(p for p in app.list_projects(conn, {}) if p["project_code"] == "INV-001")["unresolved_issues"]
        assert listed == app.overview(conn, "INV-001")["metrics"]["unresolved_issues"] == len(by_ai) - 1
        kept_ai, = conn.execute("SELECT investigation_report->'issues' FROM escalations WHERE id = %s", (case["id"],)).fetchone()
        assert kept_ai == by_ai, "the AI's own text stays as written"
        try:
            app.report_markdown(conn, "INV-001")
        except app.HttpError as err:
            assert err.status == 409
        else:
            raise AssertionError("a draft was exported")
        promises = app.commitments(conn, "INV-001")
        for p in promises:
            app.review_commitment(NoCommit(conn), {"id": p["id"], "reviewer": "Tester", "status": p["stored_status"],
                                                   "due_date": (p["due_date"] or "")[:10]})
        assert step("approve", reviewer="Tester", checks=["cause"]) == 400

        assert step("approve", **ok)["workflow"]["approved_by"] == "Tester"
        assert "approved by Tester" in app.report_markdown(conn, "INV-001")
        assert "approved_at" not in step("reopen")["workflow"]  # a mistake found after approval goes back to the check
        assert step("assign", owner="Daniel Nguyen") == 409 and step("approve", **ok)["workflow"]["approved_by"] == "Tester"
        assert step("assign", owner="Sarah Miller") == 400  # the client cannot own it
        assert step("assign", owner="Daniel Nguyen", note="call today")["workflow"]["owner"] == "Daniel Nguyen"
        assert step("resolve")["status"] == "RESOLVED"
        assert step("close")["status"] == "CLOSED"
        reopened = step("reopen")
        assert reopened["status"] == "INVESTIGATING" and not {"approved_at", "owner"} & set(reopened["workflow"])
        saved = app.stored_report(conn, "INV-001")
        assert [h["action"] for h in saved["workflow"]["history"]] == [
            "edit", "edit", "edit", "edit", "edit", "edit", "approve", "reopen", "approve", "assign", "resolve", "close", "reopen"]
        # what the model was given but did not cite
        cited = saved["report"]["ai_cited"][0]
        other, = conn.execute("SELECT id::text FROM events WHERE id <> ALL(%s::uuid[]) LIMIT 1",
                              (list(saved["report"]["alias_map"].values()),)).fetchone()
        for given, left in ((None, None), ([cited, other], [other]), ([cited], [])):
            conn.execute("UPDATE escalations SET investigation_report = investigation_report - 'retrieved' || %s::jsonb "
                         "WHERE id = %s", (json.dumps({"retrieved": given} if given else {}), case["id"]))
            unused = app.stored_report(conn, "INV-001")["unused"]
            assert (unused and [e["id"] for e in unused]) == left
        # correcting a promise after the report was written makes the report stale
        conn.execute("UPDATE escalations SET created_at = now() - interval '1 day' WHERE id = %s", (case["id"],))
        kept = next(p for p in promises if p["stored_status"] != "KEPT")
        app.review_commitment(NoCommit(conn), {"id": kept["id"], "reviewer": "Tester", "status": "KEPT"})
        assert next(p for p in app.commitments(conn, "INV-001") if p["id"] == kept["id"])["status"] == "Completed"
        assert step("approve", **ok) == 409
        assert "workflow" not in saved["report"]

        def refused(function, body):
            try:
                function(NoCommit(conn), body)
            except app.HttpError as err:
                return err.status

        first = promises[0]
        same = {"id": first["id"], "reviewer": "Tester", "status": first["stored_status"],
                "due_date": (first["due_date"] or "")[:10]}
        assert refused(app.review_commitment, {**same, "promised_by": "No Such Person"}) == 400
        assert app.review_commitment(NoCommit(conn), {**same, "promised_by": "Sarah Miller"})["changed"]
        moved = next(p for p in app.commitments(conn, "INV-001") if p["id"] == first["id"])
        assert (moved["promised_by"], moved["side"]) == ("Sarah Miller", "client")
        app.review_commitment(NoCommit(conn), {**same, "promised_by": first["promised_by"]})
        missed = {"project_code": "INV-001", "source_event_id": first["source_event_id"], "reviewer": "Tester",
                  "promised_by": "Daniel Nguyen", "description": "Added by hand", "due_date": "2026-12-01"}
        assert refused(app.add_commitment, {**missed, "project_code": "INV-002", "promised_by": "David Pham"}) == 404
        added = app.add_commitment(NoCommit(conn), missed)["id"]
        row = next(p for p in app.commitments(conn, "INV-001") if p["id"] == added)
        assert (row["status"], row["checked_by"], row["side"]) == ("Overdue", "Tester", "team")
    finally:
        conn.rollback()
        conn.close()


def test_investigation_stream():
    def fake(conn, project_code, complaint, reference_date, progress):
        if project_code == "BAD":
            raise ValueError("unknown project BAD")
        if project_code == "DOWN":
            raise RuntimeError("no model could answer: gemini: 503")
        progress("ingest", total_events=3)
        return {"id": "abc"}

    real = app.investigate
    app.investigate = fake
    try:
        with server() as call:
            body = {"project_code": "INV-001", "complaint_text": "where?", "reference_date": "2026-12-10"}
            status, text = call("/api/investigate", body)
            assert status == 200 and [json.loads(x)["stage"] for x in text.splitlines()] == ["ingest", "done"]
            status, text = call("/api/investigate", {**body, "project_code": "BAD"})
            assert json.loads(text) == {"stage": "error", "error": "unknown project BAD"}
            status, text = call("/api/investigate", {**body, "project_code": "DOWN"})
            assert json.loads(text) == {"stage": "error", "error": app.AI_DOWN}, "model names and errors stay in the log"
            with app.BUSY:
                assert call("/api/investigate", body)[0] == 409
    finally:
        app.investigate = real


def test_ask():
    def fake(conn, project_code, question):
        if project_code == "BAD":
            raise ValueError("unknown project BAD")
        if question == "boom":
            raise RuntimeError("citation guard failed")
        return {"answer": "Dana [E1].", "question": question, "alias_map": {"E1": "x"}}

    real = app.ask_project
    app.ask_project = fake
    try:
        with server() as call:
            body = {"project_code": "INV-001", "question": "Who promised it?"}
            assert call("/api/ask", body)[1]["answer"] == "Dana [E1]."
            assert call("/api/ask", {**body, "project_code": "BAD"})[0] == 400
            assert call("/api/ask", {**body, "question": "boom"}) == (502, {"error": app.AI_DOWN})
            assert call("/api/ask", {**body, "question": " "})[0] == 400
            with app.BUSY:
                assert call("/api/ask", body)[0] == 409
    finally:
        app.ask_project = real


def test_client_draft():
    real = app.stored_report, app.draft_reply
    given, flow, gate = {}, {}, {"unchecked": 0, "stale": False}

    def fake(report, complaint, client, team, promises):
        given.update(client=client, team=team, promises=[(p["description"], p["overdue"]) for p in promises])
        return {"text": "Dear client", "failed": []}

    app.stored_report = lambda conn, code: {**real[0](conn, code), "workflow": flow, "gate": gate}
    app.draft_reply = fake
    try:
        with server() as call:
            body = {"project_code": "INV-002"}
            assert call("/api/draft", body)[0] == 409 and not given, "no reply from a report nobody approved"
            flow["approved_at"] = "2026-12-15T00:00:00+00:00"
            gate["stale"] = True
            assert call("/api/draft", body)[0] == 409 and not given, "nor from one whose promises changed since"
            gate["stale"] = False
            assert call("/api/draft", body) == (200, {"text": "Dear client", "failed": []})
            assert given["client"] == "PayNova" and "Ryan Vo" in given["team"] and "Priya Shah" not in given["team"]
            # the health check due 16 December was promised to a colleague, not to the client
            assert given["promises"] == [("Release the fallback to staging", True)], given["promises"]
            assert call("/api/draft", {"project_code": "INV-001"})[0] == 200 and given["promises"] == [("deliver the UAT build", False)]
            assert call("/api/draft", {"project_code": "NOPE"})[0] == 404 and call("/api/draft", {})[0] == 400
            with app.BUSY:
                assert call("/api/draft", body)[0] == 409

            def down(*args):
                raise RuntimeError("no model could answer")

            app.draft_reply = down
            assert call("/api/draft", body) == (502, {"error": app.AI_DOWN})
    finally:
        app.stored_report, app.draft_reply = real


def test_page_data():
    from datetime import date, timedelta
    now = date(2026, 12, 10)
    assert app.brief_status("CANCELLED", now - timedelta(days=9), False, now) == "Cancelled"  # never Overdue
    with server() as call:
        status, projects = call("/api/projects")
        assert all("unresolved_issues" in p for p in projects) and projects[0]["unresolved_issues"] is not None
        assert len(call("/api/projects?escalation=INVESTIGATING")[1]) == len(projects)
        assert call("/api/projects?escalation=NOPE")[1] == []
        everything = call("/api/projects/INV-001/timeline")[1]
        people = everything["actors"]
        assert people and people == sorted(people) and {e["actor_name"] for e in everything["events"]} <= set(people)
        who = call("/api/projects/INV-001/timeline?actor=" + people[0].replace(" ", "%20"))[1]
        assert 0 < who["total"] < everything["total"] and {e["actor_name"] for e in who["events"]} == {people[0]}
        promises = call("/api/projects/INV-001/timeline?type=PROMISE")[1]
        assert promises["total"] and {e["event_type"] for e in promises["events"]} == {"PROMISE"}
        middle = everything["events"][len(everything["events"]) // 2]["occurred_at"][:10]
        late = call("/api/projects/INV-001/timeline?from=" + middle)[1]["events"]
        early = call("/api/projects/INV-001/timeline?to=" + middle)[1]["events"]  # the end day itself is left out
        assert late and early and all(e["occurred_at"][:10] >= middle for e in late)
        assert all(e["occurred_at"][:10] < middle for e in early)
        assert len(late) + len(early) == everything["total"]
        second = call("/api/projects/INV-001/timeline?page=2")[1]
        assert second["page"] == 2 and second["events"] == [] and second["total"] == everything["total"]
        assert call("/api/projects/INV-001/timeline?from=soon")[0] == 400
        found = call("/api/projects/INV-001/issues")[1]
        amap = call("/api/reports/INV-001")[1]["report"]["alias_map"]
        assert found["issues"] and all(i["latest_event_id"] == amap[i["latest_ref"]] for i in found["issues"])


def approve_unsaved(conn):
    """Mark every report approved inside the caller's transaction, which is rolled back."""
    conn.execute("UPDATE escalations SET investigation_report = jsonb_set(investigation_report, '{workflow}', "
                 "'{\"approved_at\": \"2026-12-10T00:00:00+00:00\"}') WHERE investigation_report IS NOT NULL")
    conn.execute("UPDATE commitments SET review = review - 'changed_at'")


def test_export():
    conn = connect()
    try:
        approve_unsaved(conn)
        for code in app.SCENARIOS:  # every stored report exports, even the older ones without issues
            text = app.report_markdown(conn, code)
            assert text.startswith("# Investigation report") and "## 7. Next actions" in text, code
            assert "## Sources" in text and "- [E" in text, "every cited ref is listed under Sources"
            assert "token" not in text.lower() and "pgvector" not in text, "the download is for Customer Success"
            assert "(AI-written)" in text and "approved by a person" in text
        who_section = text.split("## 2. Who was involved (from records)")[1].split("##")[0]
        assert "(" in who_section, "people are listed with their role"
    finally:
        conn.rollback()
        conn.close()


def test_projects_without_a_current_report():
    conn = connect()
    try:
        approve_unsaved(conn)
        conn.execute("UPDATE escalations SET investigation_report = investigation_report - 'issues' - 'delivered' "
                     "- 'next_actions' - 'missing_information' WHERE project_id = (SELECT id FROM projects WHERE project_code = 'INV-001')")
        listed = {p["project_code"]: p for p in app.list_projects(conn, {})}
        assert listed["INV-001"]["unresolved_issues"] is None, "an older report has no issue list: not zero issues"
        assert app.overview(conn, "INV-001")["metrics"]["unresolved_issues"] is None
        assert "Not in this report" in app.report_markdown(conn, "INV-001")
        conn.execute("DELETE FROM escalations WHERE project_id = (SELECT id FROM projects WHERE project_code = 'INV-001')")
        assert app.issues(conn, "INV-001") == {"investigated": False, "issues": []}
        assert app.overview(conn, "INV-001")["investigation"] is None
        try:
            app.report_markdown(conn, "INV-001")
        except app.HttpError as err:
            assert err.status == 404
        else:
            raise AssertionError("a report was invented")
    finally:
        conn.rollback()
        conn.close()


if __name__ == "__main__":
    for name, check in list(globals().items()):
        if name.startswith("test_"):
            check()
            print(f"ok {name}")
