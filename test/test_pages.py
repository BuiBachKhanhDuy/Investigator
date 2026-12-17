"""Opens every page of the UI in headless Chrome or Edge and checks what is on screen. Reads stored data only.
python test/test_pages.py (or pytest). Skipped, with a message, when neither browser is installed."""
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import app  # noqa: E402
from test_app import server  # noqa: E402

BROWSERS = ("C:/Program Files/Google/Chrome/Application/chrome.exe",
            "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
            "/usr/bin/google-chrome", "/usr/bin/chromium", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")

# route -> (the one visible page, texts that must be on it)
ROUTES = {
    "": ("dashboard", ["Finora", "Northstar", "PayNova", "Unresolved issues"]),
    "p/INV-001/overview": ("overview", ["Our overdue promises", "Next promised date", "Why it happened", "Communication gaps", "AI-written", "Full report"]),
    "p/INV-001/timeline": ("timeline", ["Person", "To (included)", "Daniel Nguyen"]),
    "p/INV-001/evidence": ("evidence", ["Messages the AI cites", "Read by the AI but not cited", "Messages by source"]),
    "p/INV-001/findings": ("findings", ["Status shown by", "Overdue", "Communication gaps"]),
    "p/INV-001/case": ("case", ["Client complaint", "Investigate", "How the AI worked", "All sources exist", "messages cited", "Suggested actions"]),
    "p/INV-001/report": ("report", ["1. What happened", "Open promises on record", "2. Who was involved", "Ruled out, or done as agreed",
                                        "Where it stands now", "7. Next actions"]),
    "p/INV-001/ask": ("ask", ["Who promised to resolve the issue?", "Which actions are still pending?"]),
    "p/INV-001/sources": ("sources", ["Unrelated (left out)", "Latest message"]),
    "p/INV-002/findings": ("findings", ["Commitments", "Completed", "Status shown by"]),
    "nope": ("missing", ["Nothing at", "Back to the dashboard"]),
    "p/NOPE/overview": ("missing", ["Nothing at", "Back to the dashboard"]),
    "p/INV-001/nope": ("missing", ["Back to the dashboard"]),
}


def browser():
    return next((b for b in BROWSERS if Path(b).exists()), None) or shutil.which("chrome") or shutil.which("msedge")


def visible_pages(dom: str) -> dict[str, str]:
    """page name -> its text, for every page section the browser left visible (no hidden attribute)."""
    starts = [(m.start(), m.group(1), "hidden" in m.group(0)) for m in re.finditer(r'<section[^>]*data-page="(\w+)"[^>]*>', dom)]
    out = {}
    for i, (at, name, hidden) in enumerate(starts):
        if not hidden:
            end = starts[i + 1][0] if i + 1 < len(starts) else dom.index("</main>")
            out[name] = " ".join(re.sub(r"<[^>]+>", " ", dom[at:end]).split())
    return out


def dump(exe: str, profile: str, url: str, *flags: str) -> str:
    return subprocess.run([exe, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
                           *(flags or ["--virtual-time-budget=10000"]), "--dump-dom", url],
                          capture_output=True, text=True, encoding="utf-8", timeout=90).stdout


class Slow(BaseHTTPRequestHandler):
    """An image that takes 6 s. The page's load event, and so the DOM dump, waits for it in real time."""
    def do_GET(self):
        time.sleep(6)
        self.send_error(404)

    def log_message(self, *args):
        pass


def test_promises_show_before_the_report():
    """Press Investigate with a model that fails after retrieval: the records must already be on screen."""
    exe = browser()
    if not exe:
        print("skipped: no Chrome or Edge found")
        return

    def fake(conn, project_code, complaint, reference_date, progress):
        progress("ingest", total_events=3, duration_s=0)
        progress("retrieval", embedding_s=0, sql_s=0, hits={}, total_events=3, filtered_events=2, ledger=[
            {"description": "Ship the early ledger", "promised_by": "A (DEV)", "due_date": "2030-01-05",
             "status": "BROKEN", "overdue": True}])
        raise RuntimeError("model stopped")

    real = app.investigate, app.INDEX
    slow = ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=slow.serve_forever, daemon=True).start()
    with server() as call, tempfile.TemporaryDirectory() as profile:
        page = Path(profile) / "index.html"
        # virtual time does not deliver a streamed response, so this one runs on the real clock
        page.write_text(real[1].read_text(encoding="utf-8").replace("</body>", (
            f'<img src="http://127.0.0.1:{slow.server_port}/"><script>window.confirm = () => true; '
            'setTimeout(() => $("run").click(), 1500)</script></body>')), encoding="utf-8")
        app.investigate, app.INDEX = fake, page
        try:
            url = f"http://127.0.0.1:{call.port}/#/p/INV-001/case"
            shown = visible_pages(dump(exe, profile, url, "--timeout=30000"))["case"]
        finally:
            app.investigate, app.INDEX = real
            slow.shutdown()
    for text in ("Promises on record", "Ship the early ledger", "read by AI from the messages"):
        assert text in shown, (text, shown[:600])


def test_handoff_names_nobody():
    """An approved report waits for an owner: the app must not pick one, and nothing can be assigned until a person does."""
    exe = browser()
    if not exe:
        print("skipped: no Chrome or Edge found")
        return
    real = app.stored_report

    def approved(conn, code):
        return {**real(conn, code), "status": "INVESTIGATING", "gate": {"unchecked": 0, "stale": False},
                "workflow": {"approved_at": "2026-12-15T00:00:00+00:00", "approved_by": "Tester"}}

    app.stored_report = approved
    try:
        with server() as call, tempfile.TemporaryDirectory() as profile:
            dom = dump(exe, profile, f"http://127.0.0.1:{call.port}/#/p/INV-001/case")
    finally:
        app.stored_report = real
    owner = re.search(r"Owner<select>(.*?)</select>", dom)[1]
    assert owner.startswith('<option value="">Choose a person</option>') and "selected" not in owner, owner[:300]
    assert re.search(r"<button[^>]*disabled[^>]*>Assign</button>", dom)
    assert "Suggested actions" in dom and "Owns the" not in dom and "Who should handle" not in dom


def test_a_person_can_resolve_an_issue():
    """Set the first issue to Resolved under "Something is wrong" and save: the page sends one status per issue."""
    exe = browser()
    if not exe:
        print("skipped: no Chrome or Edge found")
        return
    real, sent, before = (app.stored_report, app.update_workflow, app.INDEX), [], []

    def unapproved(conn, code):
        data = {**real[0](conn, code), "status": "INVESTIGATING", "workflow": {}}
        before[:] = [i["status"] for i in data["report"]["issues"]]
        return data

    app.stored_report, app.update_workflow = unapproved, lambda conn, body: sent.append(body) or {}
    try:
        with server() as call, tempfile.TemporaryDirectory() as profile:
            page = Path(profile) / "index.html"
            page.write_text(real[2].read_text(encoding="utf-8").replace("</body>", (
                '<script>localStorage.setItem("reviewer", "Tester"); setTimeout(() => {'
                'document.querySelector("#action select").value = "Resolved";'
                '[...document.querySelectorAll("#action button")].find(b => b.textContent === "Save correction").click(); }, 3000)'
                '</script></body>')), encoding="utf-8")
            app.INDEX = page
            dump(exe, profile, f"http://127.0.0.1:{call.port}/#/p/INV-001/case")
    finally:
        app.stored_report, app.update_workflow, app.INDEX = real
    assert len(sent) == 1 and (sent[0]["action"], sent[0]["reviewer"]) == ("edit", "Tester"), sent
    assert len(before) > 1 and sent[0]["issues"] == ["Resolved", *before[1:]], (sent[0]["issues"], before)


def test_draft_is_shown_for_editing():
    """Press "Draft client reply" on a handed-off case, with a fake writer."""
    exe = browser()
    if not exe:
        print("skipped: no Chrome or Edge found")
        return
    real = app.stored_report, app.client_draft, app.INDEX
    app.stored_report = lambda conn, code: {**real[0](conn, code), "status": "INVESTIGATING", "gate": {"unchecked": 0, "stale": False},
                                            "workflow": {"approved_at": "2026-12-15T00:00:00+00:00", "approved_by": "Tester", "owner": "Tester"}}
    written = []
    app.client_draft = lambda conn, code: written.append(code) or {"text": f"Dear client of {code}", "failed": []}
    try:
        with server() as call, tempfile.TemporaryDirectory() as profile:
            page = Path(profile) / "index.html"
            page.write_text(real[2].read_text(encoding="utf-8").replace("</body>", (
                '<script>const press = text => [...document.querySelectorAll("#action button")].find(b => b.textContent === text).click();'
                'setTimeout(() => press("Draft client reply"), 3000);'
                'setTimeout(() => { const box = document.querySelector("#action textarea"); box.value += ", edited";'
                'box.dispatchEvent(new Event("input")); window.confirm = () => false; press("Write it again"); }, 5000);'
                'setTimeout(() => { document.title = "DRAFT " + document.querySelector("#action textarea").value; }, 7000)'
                '</script></body>')), encoding="utf-8")
            app.INDEX = page
            dom = dump(exe, profile, f"http://127.0.0.1:{call.port}/#/p/INV-001/case")
    finally:
        app.stored_report, app.client_draft, app.INDEX = real
    assert "<title>DRAFT Dear client of INV-001, edited</title>" in dom and len(written) == 1, "a person's changes are not overwritten unasked"
    case = visible_pages(dom)["case"]
    for text in ("Copy reply", "Write it again", "Nothing is sent or saved"):
        assert text in case, (text, case[:600])


def test_every_page_renders():
    exe = browser()
    if not exe:
        print("skipped: no Chrome or Edge found")
        return
    with server() as call, tempfile.TemporaryDirectory() as profile:
        port = call.port
        for route, (page, texts) in ROUTES.items():
            dom = dump(exe, profile, f"http://127.0.0.1:{port}/#/{route}")
            shown = visible_pages(dom)
            assert list(shown) == [page], (route, list(shown))
            for text in texts:
                assert text in shown[page], (route, text, shown[page][:400])
            for word in ("token", "sql", "vector", "embedding", "gemini", "noise"):
                assert word not in shown[page].lower(), (route, word, "technical text on a Customer Success page")
            assert "http://" not in shown[page], (route, "a link is shown as its address")
            assert "Loading…" not in shown[page], (route, "still loading")


if __name__ == "__main__":
    for check in (test_every_page_renders, test_handoff_names_nobody, test_a_person_can_resolve_an_issue, test_draft_is_shown_for_editing, test_promises_show_before_the_report):
        check()
        print(f"ok {check.__name__}")
