"""Checks for app.py. Reads the saved reports; no model calls; the one DB write is rolled back.
python test/test_app.py (or pytest)."""
import contextlib
import http.client
import json
import sys
import threading
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
from db import connect  # noqa: E402

QUESTION = {"project_code": "INV-001", "question": "Who promised it?"}


@contextlib.contextmanager
def server(code=""):
    saved, app.ACCESS_CODE = app.ACCESS_CODE, code  # a code set in .env must not lock the other tests out
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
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
        call.cookie = response.getheader("Set-Cookie")
        kind = response.getheader("Content-Type", "")
        return response.status, json.loads(text) if kind.startswith("application/json") else text

    call.port = httpd.server_port  # for tests that need a real browser
    try:
        yield call
    finally:
        httpd.shutdown()
        httpd.server_close()
        app.ACCESS_CODE = saved


def test_login():
    with server("open sesame") as call:
        assert call("/")[0] == 200, "the page itself is open: it holds no data"
        for path in ("/api/projects", "/api/settings", "/api/reports/INV-001", "/nope"):
            assert call(path)[0] == 401, path
        assert call("/api/ask", QUESTION)[0] == 401 and call("/api/workflow", {"id": "x", "action": "approve"})[0] == 401
        assert call("/api/login", {"code": "nope"})[0] == 401 and call.cookie is None
        assert call("/api/login", {"code": ""})[0] == 400
        assert call("/api/login", {"code": "open sesame"})[0] == 200
        cookie = call.cookie
        assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Secure" not in cookie
        session = {"Cookie": cookie.split(";")[0]}
        assert call("/api/projects", None, session)[0] == 200 and call("/api/settings", None, session)[0] == 200
        assert call("/api/projects", None, {**session, "Host": "demo.example.com"})[0] == 200, "a hosted app has its own name"
        name, token = session["Cookie"].split("=")
        stamp, mac = token.split(".")
        assert call("/api/projects", None, {"Cookie": f"{name}={stamp}.{'0' * len(mac)}"})[0] == 401, "forged"
        assert call("/api/projects", None, {"Cookie": f"{name}={int(stamp) + 1}.{mac}"})[0] == 401, "time changed"
        assert call("/api/projects", None, {"Cookie": f"{name}={app.session_token(1)}"})[0] == 401, "expired"
        assert call("/api/projects", None, {"Cookie": "session=é"})[0] == 401
        secure = {"X-Forwarded-Proto": "https"}
        assert call("/api/login", {"code": "open sesame"}, secure)[0] == 200 and "; Secure" in call.cookie
        app.FAILS[:] = []
        try:
            for _ in range(10):
                assert call("/api/login", {"code": "no"})[0] == 401
            assert call("/api/login", {"code": "open sesame"})[0] == 429, "too many wrong codes, even the right one waits"
        finally:
            app.FAILS[:] = []
    with server("") as call:
        assert call("/api/projects")[0] == 200 and call("/api/login", {"code": "x"})[0] == 200 and call.cookie is None


def counts():
    with connect() as conn:
        return [conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("events", "commitments", "escalations")]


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
        status, conf = call("/api/settings")
        assert status == 200 and conf["investigator_models"] and "password" not in json.dumps(conf).lower()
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
        assert step("edit", reviewer="Tester", summary="Corrected.", gaps="one text") == 400
        assert step("edit", reviewer="Tester", summary="Corrected.", gaps=["x"] * 9) == 400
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
            "edit", "edit", "edit", "approve", "reopen", "approve", "assign", "resolve", "close", "reopen"]
        # what the model was given but did not cite
        cited = next(iter(saved["report"]["alias_map"].values()))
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
            assert call("/api/ask", {**body, "question": "boom"})[0] == 502
            assert call("/api/ask", {**body, "question": " "})[0] == 400
            with app.BUSY:
                assert call("/api/ask", body)[0] == 409
    finally:
        app.ask_project = real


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
