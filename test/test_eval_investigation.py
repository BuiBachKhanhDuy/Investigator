"""Offline checks for eval_investigation.py scoring: no model or DB calls, synthetic data only."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eval_investigation import cited_fixtures, citation_scores, flags, report_refs  # noqa: E402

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
    assert sorted(report_refs(REPORT)) == ["E1", "E1", "E1", "E2", "E2", "E9"]


def test_citation_scores():
    got = citation_scores(REPORT, IDS, {"a", "b"})
    assert got == {"refs": 6, "resolved": 5, "quotes": 1, "quotes_ok": 1, "accurate": 5}
    assert citation_scores({**REPORT, "unverified_quotes": ["E1"]}, IDS, {"a", "b"})["accurate"] == 2
    assert citation_scores(REPORT, IDS, {"a"})["resolved"] == 3, "alias to a deleted event counted"


def test_fixtures_and_flags():
    assert cited_fixtures(REPORT["root_cause"], IDS, {"a": "C-1", "b": "C-2"}) == {"C-1", "C-2"}
    verdicts = [{"id": "M1", "verdict": "YES"}, {"id": "H:x", "verdict": "PARTIAL"}, {"id": "F1", "verdict": "NO"}]
    assert flags({"verdicts": verdicts, "red_cited": []}) == "must_not 1Y/0P; herring 0Y/1P"
    assert flags({"verdicts": [], "red_cited": []}) == "none"


if __name__ == "__main__":
    for name, check in list(globals().items()):
        if name.startswith("test_"):
            check()
            print(f"ok {name}")
