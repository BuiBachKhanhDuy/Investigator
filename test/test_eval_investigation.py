"""Offline checks for eval_investigation.py scoring: no model or DB calls, synthetic data only."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import eval_investigation  # noqa: E402
from eval_ingestion import relation  # noqa: E402
from eval_investigation import cited_fixtures, citation_scores, flags, judge, proven, report_refs  # noqa: E402

REPORT = {
    "root_cause": {"summary": "Failed [E1], see [E2].", "citations": ["E9"]},
    "promises_ledger": [{"evidence_ref": "E2", "event_id": "uuid-with-E7"}],
    "causal_timeline": [{"event_ref": "E1"}],
    "evidence_citations": [{"event_ref": "E1", "verbatim_quote": "error E500 in E3"}],
    "unverified_quotes": [],
    "meta": {"note": "E8"},
}
IDS = {"E1": "a", "E2": "b"}


def test_refs():
    assert sorted(report_refs(REPORT)) == ["E1", "E1", "E1", "E2", "E9"], "ledger refs counted"


def test_citation_scores():
    got = citation_scores(REPORT, IDS, {"a", "b"})
    assert got == {"refs": 5, "resolved": 4, "quotes": 1, "quotes_ok": 1, "accurate": 4}
    assert citation_scores({**REPORT, "unverified_quotes": ["E1"]}, IDS, {"a", "b"})["accurate"] == 1
    assert citation_scores(REPORT, IDS, {"a"})["resolved"] == 3, "alias to a deleted event counted"


def test_fixtures_and_flags():
    assert cited_fixtures(REPORT["root_cause"], IDS, {"a": "C-1", "b": "C-2"}) == {"C-1", "C-2"}
    verdicts = [{"id": "M1", "verdict": "YES"}, {"id": "H:x", "verdict": "PARTIAL"}, {"id": "F1", "verdict": "NO"}]
    assert flags({"verdicts": verdicts, "red_cited": []}) == "must_not 1Y/0P; herring 0Y/1P"
    assert flags({"verdicts": [], "red_cited": []}) == "none"


def test_judge_falls_back_to_single_checks():
    checks = [{"id": "F1", "kind": "finding", "text": "a"}, {"id": "M1", "kind": "forbidden", "text": "b"}]
    sizes = []

    def fake_chat(model, system, user, schema):
        asked = json.loads(user.split("CHECKS\n")[1].split("\n\nREPORT")[0])
        sizes.append(len(asked))
        answer = {"id": "wrong", "verdict": "YES", "report_quote": "made up", "reason": "r"}
        return {"message": {"content": json.dumps([answer])}}

    real, eval_investigation.inv.chat = eval_investigation.inv.chat, fake_chat
    try:
        got = judge(checks, REPORT)
    finally:
        eval_investigation.inv.chat = real
    assert sizes == [2, 1, 1] and [v["id"] for v in got] == ["F1", "M1"]
    assert not any(v["quote_found"] for v in got)


def test_unproven_finding():
    v = {"id": "F1", "verdict": "YES", "report_quote": "made up", "quote_found": False}
    assert proven(v)["verdict"] == "UNPROVEN"
    assert proven({**v, "report_quote": "", "quote_found": True})["verdict"] == "UNPROVEN"
    assert proven({**v, "quote_found": True})["verdict"] == "YES"
    assert proven({**v, "verdict": "NO"})["verdict"] == "NO" and proven({**v, "id": "M1"})["verdict"] == "YES"


def test_parent_relation():
    def event(i, parent=None, thread=None, tags=()):
        return {"fixture_id": i, "parent_fixture_id": parent, "thread_ref": thread, "tags": list(tags)}

    root, mid = event("a", tags=["x"]), event("b", "a", "t1")
    child = event("c", "b", "t2", ["y"])
    by_id = {e["fixture_id"]: e for e in (root, mid, child)}
    assert relation(child, mid, by_id) == "exact"
    assert relation(child, root, by_id) == "earlier cause in the gold chain"
    assert relation(child, event("d", thread="t2"), by_id) == "same thread"
    assert relation(child, event("e", tags=["y"]), by_id) == "shared tag"
    assert relation(child, event("f"), by_id) is None, "no thread and no tag must not match"


if __name__ == "__main__":
    for name, check in list(globals().items()):
        if name.startswith("test_"):
            check()
            print(f"ok {name}")
