"""Checks for app.py. Reads the saved reports; no model calls; the one DB write is rolled back.
python test/test_app.py (or pytest)."""
import contextlib
import http.client
import json
import sys
import tempfile
import threading
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
from db import connect  # noqa: E402
from embed import DIMS  # noqa: E402

MESSAGE = {"project_code": "INV-001", "source_channel": "CHAT", "external_event_id": "test-app-1",
           "actor_handle": "@nobody", "occurred_at": "2026-12-10T10:00:00+07:00", "raw_content": "I will send it Friday."}


@contextlib.contextmanager
def server():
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
        kind = response.getheader("Content-Type", "")
        return response.status, json.loads(text) if kind.startswith("application/json") else text

    try:
        yield call
    finally:
        httpd.shutdown()
        httpd.server_close()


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
        assert call("/api/reports/NOPE")[0] == 404
        assert call("/api/events/" + str(uuid.uuid4()))[0] == 404
        assert call("/api/events/1'%20OR%201=1")[0] == 400
        assert call("/../db.py")[0] == 404


def test_paste_validation():
    before = counts()
    with server() as call:
        for broken, word in (({**MESSAGE, "raw_content": "  "}, "raw_content"),
                             ({**MESSAGE, "source_channel": "SMS"}, "source_channel"),
                             ({**MESSAGE, "occurred_at": "yesterday"}, "occurred_at"),
                             ({**MESSAGE, "external_event_id": 7}, "external_event_id"),
                             ({**MESSAGE, "raw_content": "x\x00"}, "raw_content"),
                             ({**MESSAGE, "project_code": "NOPE"}, "unknown project")):
            status, body = call("/api/ingest", broken)
            assert status == 400 and word in body["error"], (broken, status, body)
        assert call("/api/ingest", "{not json")[0] == 400
        assert call("/api/ingest", "[1]")[0] == 400
        assert call("/api/ingest", MESSAGE, {"Content-Type": "text/plain"})[0] == 415
        assert call("/api/ingest", MESSAGE, {"Host": "evil.example"})[0] == 403
        assert call("/api/ingest", {**MESSAGE, "raw_content": "x" * app.MAX_BODY})[0] == 413
        with connect() as conn:  # an already stored message must not be overwritten
            code, channel, external = conn.execute(
                "SELECT p.project_code, e.source_channel, e.external_event_id FROM events e "
                "JOIN projects p ON p.id = e.project_id LIMIT 1").fetchone()
        stored = {**MESSAGE, "project_code": code, "source_channel": channel, "external_event_id": external}
        assert call("/api/ingest", stored)[0] == 409
        assert call("/api/investigate", {"project_code": "INV-001", "complaint_text": ""})[0] == 400
    assert counts() == before


def test_ingest_live_rolled_back():
    class NoCommit:
        def __init__(self, conn):
            self.execute = conn.execute

        def commit(self):
            pass

    def fake_model(system, user, schema, refs=None):
        return [app.ingest.ExtractedEvent(ref=r, event_type="PROMISE", is_noise=False, tags=["Test Tag"],
                                          summary="Sends it Friday.", due_date="2026-12-11", confidence_score=1)
                for r in refs]

    before = counts()
    real = app.ingest.call_model, app.embed
    app.ingest.call_model, app.embed = fake_model, lambda texts, keep_alive=-1: [[0.1] * DIMS]
    conn = connect()
    try:
        result = app.ingest_live(NoCommit(conn), app.validate_paste(MESSAGE))
        assert result["embedded"] and result["commitment_created"] and not result["actor_known"]
        assert result["tags"] == ["test_tag"]
        embedded, origin = conn.execute(
            "SELECT embedding IS NOT NULL, raw_payload->'source_raw'->>'ingestion_origin' FROM events WHERE id = %s",
            (result["event_id"],)).fetchone()
        assert embedded and origin == "live_paste"
    finally:
        conn.rollback()
        conn.close()
        app.ingest.call_model, app.embed = real
    assert counts() == before


def test_live_cache_stays_out_of_the_benchmark_cache():
    assert app.ingest.CACHE_DIR.is_relative_to(Path(tempfile.gettempdir()))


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


if __name__ == "__main__":
    for name, check in list(globals().items()):
        if name.startswith("test_"):
            check()
            print(f"ok {name}")
