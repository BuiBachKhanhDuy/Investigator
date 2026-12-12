"""Opens every page of the UI in headless Chrome or Edge and checks what is on screen. Reads stored data only.
python test/test_pages.py (or pytest). Skipped, with a message, when neither browser is installed."""
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_app import server  # noqa: E402

BROWSERS = ("C:/Program Files/Google/Chrome/Application/chrome.exe",
            "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
            "/usr/bin/google-chrome", "/usr/bin/chromium", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")

# route -> (the one visible page, texts that must be on it)
ROUTES = {
    "": ("dashboard", ["Finora", "Northstar", "PayNova", "Unresolved issues"]),
    "p/INV-001/overview": ("overview", ["Total events", "Latest reported blockers", "Outstanding commitments", "AI-written", "From records"]),
    "p/INV-001/timeline": ("timeline", ["Message ID", "Person", "To (included)", "Daniel Nguyen"]),
    "p/INV-001/evidence": ("evidence", ["Messages the report cites", "Noise filtered by source"]),
    "p/INV-001/findings": ("findings", ["Proof it was done", "Overdue", "Communication gaps"]),
    "p/INV-001/case": ("case", ["Client complaint", "Investigate"]),
    "p/INV-001/report": ("report", ["1. What happened", "2. Who was involved", "7. Next actions", "Download report"]),
    "p/INV-001/ask": ("ask", ["Who promised to resolve the issue?", "Which actions are still pending?"]),
    "p/INV-001/sources": ("sources", ["Noise (filtered out)", "Latest message"]),
    "p/INV-002/findings": ("findings", ["Commitments", "Completed", "Proof it was done"]),
    "settings": ("settings", ["Investigation model", "Embedding model"]),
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


def test_every_page_renders():
    exe = browser()
    if not exe:
        print("skipped: no Chrome or Edge found")
        return
    with server() as call, tempfile.TemporaryDirectory() as profile:
        port = call.port
        for route, (page, texts) in ROUTES.items():
            dom = subprocess.run([exe, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
                                  "--virtual-time-budget=10000", "--dump-dom", f"http://127.0.0.1:{port}/#/{route}"],
                                 capture_output=True, text=True, encoding="utf-8", timeout=90).stdout
            shown = visible_pages(dom)
            assert list(shown) == [page], (route, list(shown))
            for text in texts:
                assert text in shown[page], (route, text, shown[page][:400])
            assert "Loading…" not in shown[page], (route, "still loading")


if __name__ == "__main__":
    test_every_page_renders()
    print("ok test_every_page_renders")
