"""Live-demo web UI (Step 7): stored reports, live investigations with stage progress, evidence drawer.

python app.py [--port 8000]   # then open http://127.0.0.1:8000
Stdlib HTTP only, served to this computer only. Writer models: llm.py; embeddings: embed.py.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import traceback
import uuid
from datetime import date, datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import embed as embedder
from db import DATA, ENV, ROOT, connect
from ingest import parse_ts
from investigator import ALIAS, ask as ask_project, investigate, is_overdue, open_promises, reference_time
from llm import CHAIN, KEYS, provider

INDEX = ROOT / "web" / "index.html"
SCENARIOS = ("INV-001", "INV-002", "INV-003")
CHECKS = ("cause", "promises", "issues", "actions")  # what a person confirms before a report counts as checked
PROMISE_STATUSES = ("PENDING", "KEPT", "DELAYED", "BROKEN", "CANCELLED")
MIGRATION = "ALTER TABLE commitments ADD COLUMN IF NOT EXISTS review JSONB"  # for databases made before reviews
MAX_BODY = 256 * 1024  # far above the longest field, a 4,000-character complaint
BUSY = threading.Lock()  # one GPU and a per-minute token quota: one model job at a time
ACCESS_CODE = os.environ.get("ACCESS_CODE") or ENV.get("ACCESS_CODE", "")  # empty: no login, for use on this computer only
SESSION_KEY = secrets.token_bytes(32)  # new at every start, so a restart signs everyone out and a cookie cannot be used to guess the code
SESSION_SECONDS = 12 * 3600
FAILS: list[float] = []  # when wrong codes were entered in the last minute


class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def session_token(now: float | None = None) -> str:
    stamp = str(int(time.time() if now is None else now))
    return f"{stamp}.{hmac.new(SESSION_KEY, stamp.encode(), hashlib.sha256).hexdigest()}"


def signed_in(cookie_header: str) -> bool:
    """True when the Cookie header carries a session this server issued less than SESSION_SECONDS ago."""
    for part in cookie_header.split(";"):
        name, _, value = part.strip().partition("=")
        if name == "session":
            stamp, _, mac = value.partition(".")
            right = hmac.new(SESSION_KEY, stamp.encode(), hashlib.sha256).hexdigest()
            return stamp.isdigit() and hmac.compare_digest(mac.encode(), right.encode()) and time.time() - int(stamp) < SESSION_SECONDS
    return False


def scenarios() -> list[dict]:
    escalations = json.loads((DATA / "queries" / "escalations.json").read_text(encoding="utf-8"))
    keys = ("project_code", "reference_date", "complaint_text", "client_vocabulary_variants")
    projects = json.loads((DATA / "seed" / "projects.json").read_text(encoding="utf-8"))
    names = {p["project_code"]: {k: p[k] for k in ("client_name", "project_name")} for p in projects}
    return [{**{k: e[k] for k in keys}, **names[e["project_code"]]}
            for e in escalations if e["project_code"] in SCENARIOS]


def stored_report(conn, project_code: str) -> dict:
    """The newest saved investigation of a project, plus what the tabs list: cited events and channel counts."""
    row = conn.execute(
        "SELECT e.id::text, e.created_at, e.complaint_text, e.applied_filters, e.total_events_in_project, "
        "e.filtered_events_count, e.investigation_report, p.id, e.status FROM escalations e "
        "JOIN projects p ON p.id = e.project_id WHERE p.project_code = %s AND e.investigation_report IS NOT NULL "
        "ORDER BY e.created_at DESC LIMIT 1", (project_code,)).fetchone()
    if not row:
        raise HttpError(404, f"no saved report for {project_code}")
    report = row[6]
    cited = list(set(report.get("alias_map", {}).values()))
    events = {r[0]: {"occurred_at": r[1].isoformat(), "source_channel": r[2], "actor_name": r[3], "summary": r[4],
                     "actor_role": r[5]}
              for r in conn.execute(
                  "SELECT e.id::text, e.occurred_at, e.source_channel, a.full_name, e.summary, a.role FROM events e "
                  "LEFT JOIN actors a ON a.id = e.actor_id WHERE e.id = ANY(%s::uuid[])", (cited,))}
    unused = None  # reports made before the list was saved: not the same as nothing left out
    if "retrieved" in report:
        unused = [{"id": r[0], "occurred_at": r[1].isoformat(), "source_channel": r[2], "actor_name": r[3], "summary": r[4]}
                  for r in conn.execute(
                      "SELECT e.id::text, e.occurred_at, e.source_channel, a.full_name, e.summary FROM events e "
                      "LEFT JOIN actors a ON a.id = e.actor_id WHERE e.id = ANY(%s::uuid[]) ORDER BY e.occurred_at, e.id",
                      (list(set(report.pop("retrieved")) - set(cited)),))]
    as_of = reference_time((row[3] or {}).get("reference_date"))[1]  # the same messages the report's counts cover
    channels = [{"channel": c, "total": total, "noise": noise} for c, total, noise in conn.execute(
        "SELECT source_channel, count(*), count(*) FILTER (WHERE is_noise) FROM events WHERE project_id = %s "
        "AND occurred_at <= %s GROUP BY 1 ORDER BY 1", (row[7], as_of))]
    workflow = report.pop("workflow", {})
    report["open_promises"] = open_promises(report.get("promises_ledger", []))
    if workflow.get("edit"):  # the stored AI text stays as written; every reader gets the person's correction
        report["root_cause"].update(summary=workflow["edit"]["summary"], edited_by=workflow["edit"]["by"])
        if "gaps" in workflow["edit"]:
            report["root_cause"]["communication_gaps"] = workflow["edit"]["gaps"]
    return {"status": row[8], "workflow": workflow, "gate": promise_gate(conn, row[7], report, row[1]), "team": project_team(conn, row[7]),
            "id": row[0], "created_at": row[1].isoformat(), "project_code": project_code, "complaint_text": row[2],
            "reference_date": (row[3] or {}).get("reference_date"), "total_events_in_project": row[4],
            "filtered_events_count": row[5], "report": report, "events": events, "unused": unused,
            "channels": channels}


def project_team(conn, project_id) -> list[dict]:
    """Our own people seen on the project, busiest first: the candidates to take over an escalation."""
    return [{"name": name, "role": role, "messages": count, "last_seen": last.isoformat()}
            for name, role, count, last in conn.execute(
                "SELECT a.full_name, a.role, count(*) FILTER (WHERE NOT e.is_noise), max(e.occurred_at) "
                "FROM events e JOIN actors a ON a.id = e.actor_id WHERE e.project_id = %s AND a.role <> 'CLIENT' "
                "GROUP BY 1, 2 ORDER BY 3 DESC, 1", (project_id,))]


def promise_gate(conn, project_id, report: dict, made: datetime) -> dict:
    """What stops approval: promises of this report nobody checked, or a promise corrected after it was written."""
    cited = [p["event_id"] for p in report.get("promises_ledger", []) if p.get("event_id")]
    unchecked, = conn.execute("SELECT count(*) FROM commitments WHERE source_event_id = ANY(%s::uuid[]) "
                              "AND review IS NULL", (cited,)).fetchone()
    stale, = conn.execute("SELECT EXISTS (SELECT 1 FROM commitments WHERE project_id = %s "
                          "AND (review->>'changed_at')::timestamptz > %s)", (project_id, made)).fetchone()
    return {"unchecked": unchecked, "stale": stale}


def gap_lines(value) -> list[str]:
    """A person's corrected communication gaps: up to 8 short texts; an empty list means the AI named none."""
    if not (isinstance(value, list) and len(value) <= 8 and all(
            isinstance(x, str) and len(x) <= 1000 and "\x00" not in x for x in value)):
        raise HttpError(400, "gaps must be a list of at most 8 texts")
    return [x.strip() for x in value if x.strip()]


def update_workflow(conn, body: dict) -> dict:
    """One human step on a saved escalation: approve (or edit first) -> assign -> resolve -> close, or reopen."""
    action = text_field(body, "action", 20)
    try:
        key = uuid.UUID(text_field(body, "id", 40))
    except ValueError:
        raise HttpError(400, "id must be a UUID") from None
    row = conn.execute("SELECT status, investigation_report->'workflow', project_id, investigation_report, created_at "
                       "FROM escalations WHERE id = %s AND investigation_report IS NOT NULL FOR UPDATE",
                       (key,)).fetchone()
    if not row:
        raise HttpError(404, "no such escalation")
    status, flow = row[0], row[1] or {}
    active = status in ("OPEN", "INVESTIGATING")
    unapproved = active and not flow.get("approved_at")
    allowed = {"approve": unapproved, "edit": unapproved,
               "assign": active and bool(flow.get("approved_at")), "resolve": active and bool(flow.get("owner")),
               "close": status == "RESOLVED", "reopen": not unapproved}
    if not allowed.get(action):
        raise HttpError(409, f"cannot {action} this case now; reload to see where it is")
    now = datetime.now(timezone.utc).isoformat()
    entry = {"action": action, "at": now}
    if action in ("approve", "assign") and promise_gate(conn, row[2], row[3], row[4])["stale"]:
        raise HttpError(409, "promise records changed after this report; investigate again")
    if action in ("approve", "edit"):
        entry["by"] = text_field(body, "reviewer", 100)  # self-declared: the app has no login
    if action == "approve":
        if body.get("checks") != list(CHECKS):
            raise HttpError(400, "confirm every section before approving")
        if promise_gate(conn, row[2], row[3], row[4])["unchecked"]:
            raise HttpError(409, "check this report's promises on the Findings page first")
        flow.update(approved_at=now, approved_by=entry["by"])
    elif action == "edit":
        edit = {"by": entry["by"], "at": now, "summary": text_field(body, "summary", 4000)}
        if body.get("gaps") is not None:  # absent: the AI's gaps stay
            edit["gaps"] = gap_lines(body["gaps"])
        unknown = set(ALIAS.findall(" ".join([edit["summary"], *edit.get("gaps", [])]))) - row[3].get("alias_map", {}).keys()
        if unknown:  # a correction may only point at messages the report already carries
            raise HttpError(400, f"unknown source {', '.join(sorted(unknown))}: use only sources the report cites")
        flow["edit"] = edit
    elif action == "assign":
        owner = text_field(body, "owner", 100)
        if owner not in [person["name"] for person in project_team(conn, row[2])]:
            raise HttpError(400, "owner must be someone on this project")
        flow["owner"] = entry["owner"] = owner
        flow["note"] = entry["note"] = text_field(body, "note", 2000, required=False)
    elif action == "reopen":  # a reopened case is checked and handed off again
        for name in ("approved_at", "approved_by", "owner", "note"):
            flow.pop(name, None)
    status = {"resolve": "RESOLVED", "close": "CLOSED", "reopen": "INVESTIGATING"}.get(action, status)
    flow["history"] = flow.get("history", []) + [entry]
    conn.execute("UPDATE escalations SET status = %s, investigation_report = "
                 "jsonb_set(investigation_report, '{workflow}', %s::jsonb), updated_at = now() WHERE id = %s",
                 (status, json.dumps(flow), key))
    conn.commit()
    return {"status": status, "workflow": flow}


def project_people(conn, project_id) -> dict:
    """name -> (actor id, role) for everyone who wrote on the project, the client included."""
    return {name: (actor, role) for name, role, actor in conn.execute(
        "SELECT DISTINCT a.full_name, a.role, a.id FROM events e JOIN actors a ON a.id = e.actor_id "
        "WHERE e.project_id = %s ORDER BY 1", (project_id,))}


def people(conn, code: str) -> list[dict]:
    return [{"name": name, "role": role} for name, (_, role) in project_people(conn, project_row(conn, code)[0]).items()]


def due_field(body: dict) -> date | None:
    day = text_field(body, "due_date", 10, required=False)
    try:
        return date.fromisoformat(day) if day else None
    except ValueError:
        raise HttpError(400, "due_date must be YYYY-MM-DD") from None


def end_of_day(day: date | None) -> datetime | None:  # the end of that business day, as ingestion writes it
    return day and datetime(day.year, day.month, day.day, 16, 59, tzinfo=timezone.utc)


def promiser(conn, project_id, name: str):
    found = project_people(conn, project_id).get(name)
    if not found:
        raise HttpError(400, "promised_by must be someone on this project")
    return found[0]


def review_commitment(conn, body: dict) -> dict:
    """A person confirms or corrects what the AI recorded about one promise. The earlier values stay in history."""
    try:
        key = uuid.UUID(text_field(body, "id", 40))
    except ValueError:
        raise HttpError(400, "id must be a UUID") from None
    reviewer, status = text_field(body, "reviewer", 100), text_field(body, "status", 20)
    if status not in PROMISE_STATUSES:
        raise HttpError(400, "unknown status")
    day, name = due_field(body), text_field(body, "promised_by", 100, required=False)
    row = conn.execute("SELECT status, due_date, review, promised_by, project_id FROM commitments WHERE id = %s "
                       "FOR UPDATE", (key,)).fetchone()
    if not row:
        raise HttpError(404, "no such promise")
    old_status, old_due, review, old_by = row[0], row[1], row[2] or {}, row[3]
    by = promiser(conn, row[4], name) if name else old_by  # empty: leave the name as it is
    old_day = old_due and old_due.astimezone(timezone.utc).date()
    due = old_due if day == old_day else end_of_day(day)  # an unchanged day keeps its stored time
    changed = status != old_status or day != old_day or by != old_by
    now = conn.execute("SELECT now()").fetchone()[0].isoformat()
    review.update(by=reviewer, at=now)
    if changed:
        review["changed_at"] = now
        review["history"] = review.get("history", []) + [
            {"by": reviewer, "at": now, "status": old_status, "due_date": old_day and old_day.isoformat(),
             "promised_by": old_by and str(old_by)}]
    # the message the AI cited as proof belongs to the status it chose, so a new status drops it
    conn.execute("UPDATE commitments SET status = %s, due_date = %s, promised_by = %s, review = %s::jsonb, "
                 "resolution_event_id = CASE WHEN %s THEN resolution_event_id END WHERE id = %s",
                 (status, due, by, json.dumps(review), status == old_status, key))
    conn.commit()
    return {"changed": changed}


def add_commitment(conn, body: dict) -> dict:
    """A person records a promise the AI missed, tied to the message that made it."""
    project_id = project_row(conn, text_field(body, "project_code", 50))[0]
    reviewer, description = text_field(body, "reviewer", 100), text_field(body, "description", 500)
    by, day = promiser(conn, project_id, text_field(body, "promised_by", 100)), due_field(body)
    try:
        source = uuid.UUID(text_field(body, "source_event_id", 40))
    except ValueError:
        raise HttpError(400, "source_event_id must be a UUID") from None
    if not conn.execute("SELECT 1 FROM events WHERE id = %s AND project_id = %s", (source, project_id)).fetchone():
        raise HttpError(404, "no such message on this project")
    now = conn.execute("SELECT now()").fetchone()[0].isoformat()
    key = uuid.uuid4()
    conn.execute("INSERT INTO commitments (id, project_id, source_event_id, promised_by, description, due_date, review) "
                 "VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb)", (key, project_id, source, by, description, end_of_day(day),
                 json.dumps({"by": reviewer, "at": now, "changed_at": now, "added": True})))
    conn.commit()
    return {"id": str(key)}


def event_detail(conn, event_id: str) -> dict:
    try:
        key = uuid.UUID(event_id)
    except ValueError:
        raise HttpError(400, "event_id must be a UUID") from None
    row = conn.execute(
        "SELECT e.occurred_at, e.source_channel, a.full_name, a.role, e.event_type, e.raw_content, "
        "e.raw_payload->'source_raw', e.external_event_id, p.id::text, p.summary, "
        "e.raw_payload ? 'link_agreed' FROM events e LEFT JOIN actors a ON a.id = e.actor_id "
        "LEFT JOIN events p ON p.id = e.parent_event_id WHERE e.id = %s", (key,)).fetchone()
    if not row:
        raise HttpError(404, "no such event")
    names = ("occurred_at", "source_channel", "actor_name", "actor_role", "event_type", "raw_content", "source_raw",
             "external_event_id")
    cause = row[8] and {"event_id": row[8], "summary": row[9], "agreed": row[10]}  # an AI link, never a fact
    return {"event_id": event_id, "cause": cause, **dict(zip(names, (row[0].isoformat(), *row[1:8])))}


def brief_status(status: str, due: date | None, resolved: bool, as_of: date) -> str:
    """The brief's statuses from the stored one. A passed deadline alone never means Completed."""
    if status == "CANCELLED":
        return "Cancelled"  # withdrawn: neither overdue nor open
    if status == "KEPT":
        return "Completed" if resolved else "Unverified"  # kept, but no event shows it
    if is_overdue(status, due and due.isoformat(), as_of.isoformat()):
        return "Overdue"
    if status == "BROKEN":
        return "Broken"  # missed, but no passed date to call it overdue
    return "In Progress" if status == "DELAYED" else "Pending"


def project_row(conn, code: str):
    row = conn.execute("SELECT id, project_name, client_name, status FROM projects WHERE project_code = %s",
                       (code,)).fetchone()
    if not row:
        raise HttpError(404, f"unknown project {code}")
    return row


def list_projects(conn, query: dict) -> list[dict]:
    q, status, escalation = query.get("q", [""])[0].lower(), query.get("status", [""])[0], query.get("escalation", [""])[0]
    rows = conn.execute(
        "SELECT p.project_code, p.project_name, p.client_name, p.status, "
        "(SELECT status FROM escalations WHERE project_id = p.id ORDER BY created_at DESC LIMIT 1), "
        "(SELECT max(occurred_at) FROM events WHERE project_id = p.id), "
        "(SELECT count(*) FROM commitments c LEFT JOIN actors a ON a.id = c.promised_by WHERE c.project_id = p.id "
        "AND c.status NOT IN ('KEPT', 'CANCELLED') AND a.role IS DISTINCT FROM 'CLIENT'), "
        # null when the newest report predates issues: not the same as no issues
        "(SELECT CASE WHEN r ? 'issues' THEN (SELECT count(*) FROM jsonb_array_elements(r->'issues') i "
        "WHERE i->>'status' <> 'Resolved') END FROM (SELECT investigation_report r FROM escalations "
        "WHERE project_id = p.id AND investigation_report IS NOT NULL ORDER BY created_at DESC LIMIT 1) x) "
        "FROM projects p ORDER BY 6 DESC NULLS LAST, 1").fetchall()
    return [{"project_code": r[0], "project_name": r[1], "client_name": r[2], "status": r[3], "escalation_status": r[4],
             "last_activity": r[5] and r[5].isoformat(), "open_commitments": r[6], "unresolved_issues": r[7]}
            for r in rows if (not status or r[3] == status) and (not escalation or r[4] == escalation)
            and q in f"{r[0]} {r[1]} {r[2]}".lower()]


def data_until(conn, project_id) -> date:
    """The day of the newest message: what "overdue" is judged against. The demo data is fixed, so the machine clock
    would turn more promises overdue every day. shortcut: use today once messages arrive continuously."""
    newest, = conn.execute("SELECT max(occurred_at) FROM events WHERE project_id = %s", (project_id,)).fetchone()
    return newest.date() if newest else date.today()


def commitments(conn, code: str) -> list[dict]:
    project_id = project_row(conn, code)[0]
    as_of = data_until(conn, project_id)
    return [{"id": r[0], "description": r[1], "promised_by": r[2], "created_at": r[3].isoformat(),
             "due_date": r[4] and r[4].isoformat(), "stored_status": r[5], "checked_by": r[8],
             # a person confirming KEPT is proof enough
             "status": brief_status(r[5], r[4] and r[4].date(), bool(r[6] or r[8]), as_of),
             "as_of": as_of.isoformat(),
             "promised_to": r[9], "side": "client" if r[10] == "CLIENT" else "team",
             "source_event_id": r[7], "resolution_event_id": r[6] and str(r[6])}
            for r in conn.execute(
                "SELECT c.id::text, c.description, a.full_name, e.occurred_at, c.due_date, c.status, c.resolution_event_id, "
                "c.source_event_id::text, c.review->>'by', t.full_name, a.role FROM commitments c "
                "JOIN events e ON e.id = c.source_event_id LEFT JOIN actors a ON a.id = c.promised_by "
                "LEFT JOIN actors t ON t.id = c.promised_to WHERE c.project_id = %s "
                "ORDER BY e.occurred_at, c.description", (project_id,))]


def overview(conn, code: str) -> dict:
    project_id, name, client, status = project_row(conn, code)
    events, signal = conn.execute("SELECT count(*), count(*) FILTER (WHERE NOT is_noise) FROM events "
                                  "WHERE project_id = %s", (project_id,)).fetchone()
    items = commitments(conn, code)
    try:
        report = stored_report(conn, code)
    except HttpError:
        report = None  # no investigation yet: say so rather than invent a summary
    root = report and report["report"].get("root_cause")
    return {"project_code": code, "project_name": name, "client_name": client, "status": status,
            "as_of": data_until(conn, project_id).isoformat(),
            "metrics": {"total_events": events, "signal_events": signal, "total_commitments": len(items),
                        "overdue_commitments": sum(c["status"] == "Overdue" and c["side"] == "team" for c in items),
                        "unverified_commitments": sum(c["status"] == "Unverified" and c["side"] == "team"
                                                      for c in items),
                        "unresolved_issues": sum(i["status"] != "Resolved" for i in report["report"]["issues"])
                        if report and "issues" in report["report"] else None},  # None: report predates issues
            "investigation": report and {"id": report["id"], "created_at": report["created_at"],
                                         "status": report["status"], "complaint_text": report["complaint_text"],
                                         "summary": root and root["summary"],
                                         "contributing_factors": root and root["contributing_factors"]}}


def issues(conn, code: str) -> dict:
    """Issues come from the latest report; without one there are none to show, which is not the same as none exist."""
    project_row(conn, code)
    try:
        report = stored_report(conn, code)
    except HttpError:
        return {"investigated": False, "issues": []}
    amap = report["report"].get("alias_map", {})
    return {"investigated": True, "created_at": report["created_at"],
            "issues": [{**i, "latest_event_id": amap.get(i.get("latest_ref"))} for i in report["report"].get("issues", [])]}


def report_markdown(conn, code: str) -> str:
    """The stored report as Markdown, answering the brief's seven questions. Refs [E3] are listed under Sources."""
    data = stored_report(conn, code)
    if not data["workflow"].get("approved_at") or data["gate"]["stale"]:
        raise HttpError(409, "a draft cannot be exported: a person has to check the report first")
    r, events = data["report"], data["events"]
    name = project_row(conn, code)
    none = "_None recorded._"
    bullets = lambda items: "\n".join(f"- {x}" for x in items) or none
    day = lambda iso: (iso or "")[:10] or "no date"
    ledger = r.get("promises_ledger", [])
    people = sorted({f"{e['actor_name']} ({e['actor_role'].lower().replace('_', ' ')})" if e.get("actor_role") else e["actor_name"]
                     for e in events.values() if e["actor_name"]})
    flow = data["workflow"]
    checked = (f"Checked and approved by {flow.get('approved_by', 'a person')} on {day(flow['approved_at'])}"
               + (f"; owner {flow['owner']}" if flow.get("owner") else "")
               + (f"; conclusion corrected by {flow['edit']['by']}" if flow.get("edit") else "") + ".")
    open_issues = [i for i in r.get("issues", []) if i["status"] != "Resolved"]
    new = "_Not in this report; investigate again to add it._"
    parts = [f"# Investigation report: {name[2]}, {name[1]} ({code})",
             f"Complaint: {data['complaint_text']}", f"Report of {day(data['created_at'])}, as of {day(data['reference_date'])}. "
             f"Status: {data['status']}. {checked}",
             "Sections marked 'from records' are read from stored data; 'AI-written' sections are model text "
             "that cites messages, and must be checked against them.", "",
             "## 1. What happened (AI-written)", r["root_cause"]["summary"], "",
             *[f"- {day(s['occurred_at'])}: {s['summary']} [{s['event_ref']}]" for s in r.get("causal_timeline", [])], "",
             "### Open promises on record (from records)",
             bullets(f"{p['description']} ({p['promised_by']}, due {day(p['due_date'])}) [{p['evidence_ref'].strip('[]')}]"
                     for p in r["open_promises"]), "",
             "## 2. Who was involved (from records)", ", ".join(people) or none, "",
             "## 3. What was promised (from records)",
             bullets(f"{p['description']} ({p['promised_by']}, promised {day(p['promised_at'])}, due {day(p['due_date'])}, "
                     f"{p['status'].lower()}{', overdue' if p['overdue'] else ''}"
                     f"{', the client’s own' if p.get('side') == 'client' else ''}) [{p['evidence_ref'].strip('[]')}]"
                     for p in ledger), "",
             "## 4. What was delivered (from records: kept commitments only)", bullets(r["delivered"]) if "delivered" in r else new, "",
             "## 5. What went wrong (AI-written)", bullets(r["root_cause"]["contributing_factors"] + r["root_cause"]["communication_gaps"]), "",
             "## 6. What remains unresolved (AI-written)",
             bullets([f"{i['description']} ({i['status']}{', owner ' + i['owner'] if i['owner'] else ''})"
                      for i in open_issues]) if "issues" in r else new,
             "", "## 7. Next actions (AI-written suggestions)", bullets(r["next_actions"]) if "next_actions" in r else new, "",
             "## Not settled by the evidence", bullets(r["missing_information"]) if "missing_information" in r else new, "",
             "## How this report was produced",
             bullets(f"{s['step']}: {s['model'] or s['engine']}; tokens in {'not recorded' if s['input_tokens'] is None else s['input_tokens']}, "
                     f"out {'not recorded' if s['output_tokens'] is None else s['output_tokens']}"
                     for s in r.get("meta", {}).get("steps", [])) if r.get("meta", {}).get("steps") else new, "",
             "## Sources"]
    for alias, event_id in r.get("alias_map", {}).items():
        e = events.get(event_id, {})
        parts.append(f"- [{alias}] {day(e.get('occurred_at'))}, {e.get('source_channel', '?')}, "
                     f"{e.get('actor_name') or 'unknown'}: {e.get('summary') or ''} (event {event_id})")
    return "\n".join(parts) + "\n"


def sources(conn, code: str) -> list[dict]:
    """Per source channel: what was stored and what the noise filter dropped."""
    project_id = project_row(conn, code)[0]
    return [{"channel": r[0], "total": r[1], "noise": r[2], "kept": r[1] - r[2], "last_at": r[3].isoformat()}
            for r in conn.execute(
                "SELECT source_channel, count(*), count(*) FILTER (WHERE is_noise), max(occurred_at) "
                "FROM events WHERE project_id = %s GROUP BY 1 ORDER BY 1", (project_id,))]


def settings() -> dict:
    """Read-only: what the app runs on. No secrets: the database password never leaves .env."""
    ready = lambda model: bool(ENV.get(KEYS[provider(model)])) and (
        provider(model) != "cloudflare" or bool(ENV.get("CLOUDFLARE_ACCOUNT_ID")))
    listed = lambda models: [{"model": m, "engine": provider(m), "ready": ready(m)} for m in models]
    return {"investigator_models": listed(CHAIN), "embedding_models": listed(embedder.MODELS),
            "database": ENV["DB_NAME"], "model_job_running": BUSY.locked()}


def timeline(conn, code: str, query: dict) -> dict:
    project_id = project_row(conn, code)[0]
    where, args = ["e.project_id = %s", "NOT e.is_noise"], [project_id]
    for name, column in (("channel", "e.source_channel"), ("type", "e.event_type"), ("actor", "a.full_name")):
        if query.get(name, [""])[0]:
            where.append(f"{column} = %s")
            args.append(query[name][0])
    for name, op in (("from", ">="), ("to", "<")):
        if query.get(name, [""])[0]:
            try:
                args.append(parse_ts(query[name][0]))
            except ValueError:
                raise HttpError(400, f"{name} must be an ISO-8601 date") from None
            where.append(f"e.occurred_at {op} %s")
    try:
        page = max(int(query.get("page", ["1"])[0]), 1)
    except ValueError:
        raise HttpError(400, "page must be a number") from None
    size = 50
    sql = "FROM events e LEFT JOIN actors a ON a.id = e.actor_id WHERE " + " AND ".join(where)
    total = conn.execute("SELECT count(*) " + sql, args).fetchone()[0]
    rows = conn.execute("SELECT e.id::text, e.occurred_at, a.full_name, e.event_type, e.summary, e.source_channel, "
                        "e.external_event_id " + sql + " ORDER BY e.occurred_at, e.id LIMIT %s OFFSET %s",
                        (*args, size, (page - 1) * size)).fetchall()
    people = [r[0] for r in conn.execute(
        "SELECT DISTINCT a.full_name FROM events e JOIN actors a ON a.id = e.actor_id "
        "WHERE e.project_id = %s AND NOT e.is_noise ORDER BY 1", (project_id,))]
    return {"total": total, "page": page, "page_size": size, "actors": people,
            "events": [{"id": r[0], "occurred_at": r[1].isoformat(), "actor_name": r[2], "event_type": r[3],
                        "summary": r[4], "source_channel": r[5], "external_event_id": r[6]} for r in rows]}


def text_field(body: dict, name: str, limit: int, required: bool = True) -> str:
    value = body.get(name) or ""
    if not isinstance(value, str) or "\x00" in value:
        raise HttpError(400, f"{name} must be text")
    if required and not value.strip():
        raise HttpError(400, f"{name} is required")
    if len(value) > limit:
        raise HttpError(400, f"{name} is longer than {limit} characters")
    return value if name == "complaint_text" else value.strip()


PROJECT_VIEWS = {"overview": overview, "timeline": timeline, "commitments": commitments, "issues": issues,
                 "sources": sources, "people": people}


class Handler(BaseHTTPRequestHandler):
    def send(self, status: int, body, content_type: str = "application/json", download: str | None = None,
             cookie: str | None = None) -> None:
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if download:
            self.send_header("Content-Disposition", download)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def handle_safely(self, action) -> None:
        try:
            # without a login code only this computer may use it: refuse other Host names (DNS rebinding)
            if not ACCESS_CODE and self.headers.get("Host", "").rsplit(":", 1)[0] not in ("127.0.0.1", "localhost"):
                raise HttpError(403, "local access only")
            # the page itself carries no data, so it is served to everyone; every other path needs the code
            if ACCESS_CODE and urlsplit(self.path).path not in ("/", "/api/login") and not signed_in(self.headers.get("Cookie", "")):
                raise HttpError(401, "login required")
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
        url = urlsplit(self.path)
        path, query = url.path, parse_qs(url.query)
        if path == "/":
            return self.send(200, INDEX.read_bytes(), "text/html")
        if path == "/api/settings":
            return self.send(200, settings())
        if path == "/api/projects":
            with connect() as conn:
                return self.send(200, list_projects(conn, query))
        parts = path.strip("/").split("/")
        if len(parts) == 4 and parts[:2] == ["api", "projects"] and parts[3] in PROJECT_VIEWS:
            with connect() as conn:
                load = PROJECT_VIEWS[parts[3]]
                return self.send(200, load(conn, parts[2], query) if parts[3] == "timeline" else load(conn, parts[2]))
        if path == "/api/scenarios":
            return self.send(200, scenarios())
        if path.startswith("/api/reports/") and path.endswith("/export"):
            with connect() as conn:
                text = report_markdown(conn, path[len("/api/reports/"):-len("/export")])
            return self.send(200, text.encode(), "text/markdown", "attachment; filename=investigation-report.md")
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

    def login(self) -> None:
        code = text_field(self.body(), "code", 200)
        if not ACCESS_CODE:  # no login is set up: nothing to enter
            return self.send(200, {"ok": True})
        now = time.time()
        FAILS[:] = [t for t in FAILS if now - t < 60]
        # shortcut: counted for everyone, not per address (behind a proxy every address is the proxy's); wrong codes from one
        # person can lock the others out for a minute. Upgrade to per-address when a real client address is available.
        if len(FAILS) >= 10:
            raise HttpError(429, "too many wrong codes; wait a minute")
        if not hmac.compare_digest(code.encode(), ACCESS_CODE.encode()):
            FAILS.append(now)
            raise HttpError(401, "wrong code")
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
        self.send(200, {"ok": True}, cookie=f"session={session_token()}; Max-Age={SESSION_SECONDS}; Path=/; HttpOnly; SameSite=Strict{secure}")

    def post(self) -> None:
        if self.path == "/api/login":
            return self.login()
        human = {"/api/workflow": update_workflow, "/api/commitments/review": review_commitment,
                 "/api/commitments/add": add_commitment}
        if self.path in human:  # no model involved, so it does not wait for BUSY
            body = self.body()
            with connect() as conn:
                result = human[self.path](conn, body)
            return self.send(200, result)
        if self.path == "/api/ask":
            body = self.body()
            args = (text_field(body, "project_code", 50), text_field(body, "question", 1000))
            run = lambda: self.run_ask(*args)  # noqa: E731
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

    def run_ask(self, project_code: str, question: str) -> None:
        try:
            with connect() as conn:
                result = ask_project(conn, project_code, question)
        except ValueError as err:
            raise HttpError(400, str(err)) from err
        except RuntimeError as err:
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
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))  # a host sets HOST=0.0.0.0
    args = parser.parse_args()
    with connect() as conn:
        conn.execute(MIGRATION)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"The Investigator: http://{args.host}:{args.port}  (Ctrl+C to stop)")
    if args.host != "127.0.0.1" and not ACCESS_CODE:
        raise SystemExit("Refusing to listen beyond this computer without ACCESS_CODE.")
    if not ACCESS_CODE:
        print("No ACCESS_CODE set: there is no login. Use only on this computer.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
