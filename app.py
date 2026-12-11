"""Live-demo web UI (Step 7): stored reports, live investigations with stage progress, evidence drawer, live paste.

python app.py [--port 8000]   # then open http://127.0.0.1:8000
Stdlib HTTP only, local only. Models: the same local Ollama models as investigator.py and embed.py.
"""
from __future__ import annotations

import argparse
import json
import os
import tempfile
import threading
import time
import traceback
import uuid
from datetime import timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import ingest
from db import DATA, ROOT, connect
from embed import SELECT_FOR_EMBEDDING, embed, event_text, to_pg
from investigator import MODEL, investigate

INDEX = ROOT / "web" / "index.html"
SCENARIOS = ("INV-001", "INV-002", "INV-003")
MAX_BODY = 256 * 1024  # 20,000 characters of any script fit
BUSY = threading.Lock()  # one GPU: one model job at a time
ingest.MODEL = os.environ.get("EXTRACTOR_MODEL", MODEL)  # this branch is local-only; ingest.py defaults to Gemini
ingest.CACHE_DIR = Path(tempfile.gettempdir()) / "investigator_live_cache"  # leave .extract_cache/ alone


class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def scenarios() -> list[dict]:
    escalations = json.loads((DATA / "queries" / "escalations.json").read_text(encoding="utf-8"))
    keys = ("project_code", "reference_date", "complaint_text", "client_vocabulary_variants")
    return [{k: e[k] for k in keys} for e in escalations if e["project_code"] in SCENARIOS]


def stored_report(conn, project_code: str) -> dict:
    """The newest saved investigation of a project, plus what the tabs list: cited events and channel counts."""
    row = conn.execute(
        "SELECT e.id::text, e.created_at, e.complaint_text, e.applied_filters, e.total_events_in_project, "
        "e.filtered_events_count, e.investigation_report, p.id FROM escalations e "
        "JOIN projects p ON p.id = e.project_id WHERE p.project_code = %s AND e.investigation_report IS NOT NULL "
        "ORDER BY e.created_at DESC LIMIT 1", (project_code,)).fetchone()
    if not row:
        raise HttpError(404, f"no saved report for {project_code}")
    report = row[6]
    cited = list(set(report.get("alias_map", {}).values()))
    events = {r[0]: {"occurred_at": r[1].isoformat(), "source_channel": r[2], "actor_name": r[3], "summary": r[4]}
              for r in conn.execute(
                  "SELECT e.id::text, e.occurred_at, e.source_channel, a.full_name, e.summary FROM events e "
                  "LEFT JOIN actors a ON a.id = e.actor_id WHERE e.id = ANY(%s::uuid[])", (cited,))}
    channels = [{"channel": c, "total": total, "noise": noise} for c, total, noise in conn.execute(
        "SELECT source_channel, count(*), count(*) FILTER (WHERE is_noise) FROM events WHERE project_id = %s "
        "GROUP BY 1 ORDER BY 1", (row[7],))]
    return {"id": row[0], "created_at": row[1].isoformat(), "project_code": project_code, "complaint_text": row[2],
            "reference_date": (row[3] or {}).get("reference_date"), "total_events_in_project": row[4],
            "filtered_events_count": row[5], "report": report, "events": events, "channels": channels}


def event_detail(conn, event_id: str) -> dict:
    try:
        key = uuid.UUID(event_id)
    except ValueError:
        raise HttpError(400, "event_id must be a UUID") from None
    row = conn.execute(
        "SELECT e.occurred_at, e.source_channel, a.full_name, a.role, e.event_type, e.raw_content, "
        "e.raw_payload->'source_raw', e.external_event_id FROM events e "
        "LEFT JOIN actors a ON a.id = e.actor_id WHERE e.id = %s", (key,)).fetchone()
    if not row:
        raise HttpError(404, "no such event")
    names = ("occurred_at", "source_channel", "actor_name", "actor_role", "event_type", "raw_content", "source_raw",
             "external_event_id")
    return {"event_id": event_id, **dict(zip(names, (row[0].isoformat(), *row[1:])))}


def text_field(body: dict, name: str, limit: int, required: bool = True) -> str:
    value = body.get(name) or ""
    if not isinstance(value, str) or "\x00" in value:
        raise HttpError(400, f"{name} must be text")
    if required and not value.strip():
        raise HttpError(400, f"{name} is required")
    if len(value) > limit:
        raise HttpError(400, f"{name} is longer than {limit} characters")
    return value if name in ("raw_content", "complaint_text") else value.strip()


def validate_paste(body: dict) -> dict:
    """The live-message contract of ingest.py, checked before anything touches a model or the database."""
    message = {"project_code": text_field(body, "project_code", 50),
               "source_channel": text_field(body, "source_channel", 30),
               "external_event_id": text_field(body, "external_event_id", 200),
               "actor_handle": text_field(body, "actor_handle", 200, required=False),
               "occurred_at": text_field(body, "occurred_at", 40),
               "raw_content": text_field(body, "raw_content", 20000)}
    if message["source_channel"] not in ingest.CHANNELS:
        raise HttpError(400, f"source_channel must be one of {', '.join(ingest.CHANNELS)}")
    try:
        at = ingest.parse_ts(message["occurred_at"])
    except ValueError:
        raise HttpError(400, "occurred_at must be an ISO-8601 timestamp, e.g. 2026-12-10T09:30:00+07:00") from None
    message["occurred_at"] = at.replace(tzinfo=at.tzinfo or timezone.utc).isoformat()
    message["source_raw"] = {"ingestion_origin": "live_paste"}  # how to find pasted rows again
    return message


def ingest_live(conn, message: dict) -> dict:
    """Classify, store and embed one pasted message, in one transaction.

    Only Pass 1 runs: Pass 2 would rewrite parent links and commitment statuses across the whole project."""
    start = time.perf_counter()
    code = message["project_code"]
    project = conn.execute("SELECT id, project_name, client_name FROM projects WHERE project_code = %s",
                           (code,)).fetchone()
    if not project:
        raise HttpError(400, f"unknown project {code}")
    if conn.execute("SELECT 1 FROM events WHERE project_id = %s AND source_channel = %s AND external_event_id = %s",
                    (project[0], message["source_channel"], message["external_event_id"])).fetchone():
        raise HttpError(409, "this external_event_id is already stored for that project and channel; "
                             "a paste never overwrites an event")
    actors = {(c, h): actor for c, h, actor in conn.execute(
        "SELECT channel, external_handle, actor_id FROM actor_identities")}
    events = ingest.prepare([message])
    projects = {code: tuple(project)}
    ingest.extract(events, projects)
    extracted = time.perf_counter()
    ingest.persist(conn, events, projects, actors, reset=False)
    (event,) = events
    out = event["out"]
    noise = out.event_type == "CHATTER"
    if not noise:
        row = conn.execute(SELECT_FOR_EMBEDDING + "WHERE e.id = %s", (event["id"],)).fetchone()
        vector = embed([event_text(*row[1:])], keep_alive=0)[0]
        conn.execute("UPDATE events SET embedding = %s::vector WHERE id = %s", (to_pg(vector), event["id"]))
    stored_tags, = conn.execute("SELECT tags FROM events WHERE id = %s", (event["id"],)).fetchone()
    conn.commit()
    return {"event_id": str(event["id"]), "event_type": out.event_type, "is_noise": noise, "tags": stored_tags,
            "summary": out.summary, "embedded": not noise, "commitment_created": out.event_type == "PROMISE",
            "actor_known": (event["source_channel"], event["actor_handle"]) in actors, "model": ingest.MODEL,
            "extract_s": round(extracted - start, 2), "total_s": round(time.perf_counter() - start, 2)}


class Handler(BaseHTTPRequestHandler):
    def send(self, status: int, body, content_type: str = "application/json") -> None:
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def handle_safely(self, action) -> None:
        try:
            # the server has no login: refuse other Host names (DNS rebinding)
            if self.headers.get("Host", "").rsplit(":", 1)[0] not in ("127.0.0.1", "localhost"):
                raise HttpError(403, "local access only")
            action()
        except HttpError as err:
            self.send(err.status, {"error": str(err)})
        except Exception:
            traceback.print_exc()
            self.send(500, {"error": "server error; see the terminal running app.py"})

    def do_GET(self) -> None:
        self.handle_safely(self.get)

    def do_POST(self) -> None:
        self.handle_safely(self.post)

    def get(self) -> None:
        path = self.path.split("?")[0]
        if path == "/":
            return self.send(200, INDEX.read_bytes(), "text/html")
        if path == "/api/scenarios":
            return self.send(200, scenarios())
        for prefix, load in (("/api/reports/", stored_report), ("/api/events/", event_detail)):
            if path.startswith(prefix):
                with connect() as conn:
                    result = load(conn, path[len(prefix):])
                return self.send(200, result)
        raise HttpError(404, "not found")

    def body(self) -> dict:
        # a JSON content type cannot be sent cross-site without a preflight, which is never granted
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            raise HttpError(415, "send application/json")
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            self.rfile.read(min(length, 8 * MAX_BODY))  # closing on unread data would reset the connection
            raise HttpError(413, "body too large")
        if length <= 0:
            raise HttpError(400, "body missing")
        try:
            body = json.loads(self.rfile.read(length))
        except ValueError:
            raise HttpError(400, "body is not valid JSON") from None
        if not isinstance(body, dict):
            raise HttpError(400, "body must be a JSON object")
        return body

    def post(self) -> None:
        if self.path == "/api/ingest":
            message = validate_paste(self.body())
            run = lambda: self.run_ingest(message)  # noqa: E731
        elif self.path == "/api/investigate":
            body = self.body()
            args = (text_field(body, "project_code", 50), text_field(body, "complaint_text", 4000),
                    text_field(body, "reference_date", 40, required=False) or None)
            run = lambda: self.run_investigation(*args)  # noqa: E731
        else:
            raise HttpError(404, "not found")
        if not BUSY.acquire(blocking=False):
            raise HttpError(409, "a model job is already running; wait for it to finish")
        try:
            run()
        finally:
            BUSY.release()

    def run_ingest(self, message: dict) -> None:
        try:
            with connect() as conn:
                result = ingest_live(conn, message)
        except (RuntimeError, ValueError, SystemExit) as err:  # SystemExit: ingest.py's "model skipped the item"
            raise HttpError(502, str(err)) from err
        self.send(200, result)

    def run_investigation(self, project_code: str, complaint: str, reference_date: str | None) -> None:
        """Newline-delimited JSON: one line per finished stage, then {"stage": "done"} or {"stage": "error"}."""
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        def line(stage: str, **info) -> None:
            try:
                self.wfile.write((json.dumps({"stage": stage, **info}) + "\n").encode())
                self.wfile.flush()
            except OSError:  # the page was closed; the run still finishes and is saved
                pass

        try:
            with connect() as conn:
                result = investigate(conn, project_code, complaint, reference_date, progress=line)
            line("done", id=result["id"])
        except (RuntimeError, ValueError) as err:
            line("error", error=str(err))
        except Exception:
            traceback.print_exc()
            line("error", error="server error; see the terminal running app.py")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"The Investigator: http://127.0.0.1:{args.port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
