"""Offline checks for eval_investigation.py scoring: no model or DB calls, synthetic data only."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import eval_investigation  # noqa: E402
from eval_ingestion import relation  # noqa: E402
from eval_investigation import cited_fixtures, citation_scores, flags, judge, precision, proven, report_refs  # noqa: E402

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


def test_judge_one_call_per_case():
    """Two reports of one case: one request, run aliases replaced by message ids, made-up quotes caught."""
    report = {"root_cause": {"summary": "UAT slipped [E1]. Nobody was told.", "contributing_factors": ["Scope grew [E2]"],
                             "communication_gaps": []},
              "promises_ledger": [{"evidence_ref": "[E2]", "event_id": "b"}],
              "causal_timeline": [{"occurred_at": "2030-01-02T09:00:00+07:00", "event_ref": "E1", "event_id": "a",
                                   "summary": "Due date set"}]}
    case = [{"ids": IDS, "report": report}, {"ids": IDS, "report": report}]
    checks = [{"id": "F1", "kind": "finding", "text": "UAT slipped"}]
    calls = []

    def fake(system, user, schema, refs, model):
        items = json.loads(user.split("ITEMS\n")[1])
        calls.append((user, model))
        assert sorted(refs) == sorted(item["ref"] for item in items)
        return [eval_investigation.Verdict(
            ref=item["ref"], verdict="PARTIAL" if item["ref"] == "r2:S1" else "YES", reason="r",
            report_quote="" if item["kind"] == "claim" else "UAT slipped [C-1]." if item["ref"] == "r1:F1" else "made up")
            for item in items]

    real, eval_investigation.ingest.call_model = eval_investigation.ingest.call_model, fake
    try:
        judge(case, checks, "[C-1] message", {"a": "C-1", "b": "C-2"})
    finally:
        eval_investigation.ingest.call_model = real
    (user, model), = calls
    assert model == eval_investigation.JUDGE_MODEL and "[C-1] message" in user and "[E1]" not in user
    first, second = case
    assert [c["text"] for c in first["claims"]] == [
        "UAT slipped [C-1].", "Nobody was told.", "Scope grew [C-2]", "2030-01-02 Due date set [C-1]"]
    assert proven(first["verdicts"][0])["verdict"] == "YES"
    assert proven(second["verdicts"][0])["verdict"] == "UNPROVEN", "a quote that is not in the report does not count"
    assert precision(first["claims"]).startswith("100%") and precision(second["claims"]).startswith("75%")
    assert precision([]) == "not judged"


def test_unproven_finding():
    v = {"id": "F1", "verdict": "YES", "report_quote": "made up", "quote_found": False}
    assert proven(v)["verdict"] == "UNPROVEN"
    assert proven({**v, "report_quote": "", "quote_found": True})["verdict"] == "UNPROVEN"
    assert proven({**v, "quote_found": True})["verdict"] == "YES"
    assert proven({**v, "verdict": "NO"})["verdict"] == "NO" and proven({**v, "id": "M1"})["verdict"] == "YES"


def test_ledger_ok():
    gold = {"status": "BROKEN", "due_date": "2026-11-27T16:59:00Z", "flagged_by_overdue_rule": True}
    row = lambda status, due: {"status": status, "overdue": status != "KEPT", "due_date": due}
    two = [row("BROKEN", "2026-11-27"), row("PENDING", "2026-12-01")]
    assert eval_investigation.ledger_ok(two, gold) and eval_investigation.ledger_ok(two[::-1], gold)
    assert not eval_investigation.ledger_ok([row("PENDING", "2026-11-27"), row("BROKEN", "2026-12-01")], gold)
    assert not eval_investigation.ledger_ok([], gold)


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
