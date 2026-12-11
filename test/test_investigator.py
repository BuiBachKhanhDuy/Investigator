"""Offline checks for investigator.py: no model or DB calls. python test/test_investigator.py (or pytest)."""
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import investigator  # noqa: E402
from investigator import Report, build_ledger, format_context, resolve_aliases, unverified_quotes  # noqa: E402


def row(**over):
    return {"event_id": uuid.uuid4(), "occurred_at": datetime(2030, 1, 2, tzinfo=timezone.utc),
            "source_channel": "EMAIL", "event_type": "BLOCKER", "finding_type": "EVIDENCE_MATCH",
            "actor_name": "A", "actor_role": "DEV", "metric_detail": "0.5", "summary": "s",
            "raw_content": "The  job\nfailed.", **over}


def tracker(due, status="PENDING"):
    return row(source_channel="COMMITMENT_TRACKER", event_type=status, metric_detail=f"Due: {due}")


REPORT = {
    "root_cause": {"summary": "Job failed [E1].", "contributing_factors": ["late [E2, E3]"],
                   "communication_gaps": [], "citations": ["E1", "E9"]},
    "promises_ledger": [{"description": "d", "promised_by": "A", "due_date": None, "status": "PENDING",
                         "overdue": False, "evidence_ref": "[E2]", "notes": ""}],
    "causal_timeline": [{"occurred_at": "2030-01-02", "event_ref": "E1", "role_in_chain": "root", "summary": "s"}],
    "evidence_citations": [{"event_ref": "E1", "verbatim_quote": "The job failed."}],
}


def test_format_context():
    first = row()
    made = datetime(2029, 12, 30, tzinfo=timezone.utc)
    rows = [first, {**tracker("2030-01-05"), "promised_at": made}, tracker("N/A", "KEPT"), row(event_id=first["event_id"], actor_name=None)]
    gap = row(event_id=first["event_id"], finding_type="SILENCE_GAP_48H", metric_detail="Silent gap of 50.0h")
    lone = tracker("2030-01-05")  # its message is not retrieved on its own, so it must carry the text itself
    rows += [gap, lone]
    text, ids, raws = format_context(rows, "2030-02-01")
    assert list(ids) == list(raws) == ["E1", "E2", "E3", "E4", "E5", "E6"]
    assert ids["E1"] == str(first["event_id"]) == ids["E4"] and raws["E1"] == first["raw_content"]
    blocks = text.split("\n\n")
    assert blocks[0] == "[E1] 2030-01-02 00:00 | EMAIL | BLOCKER | A (DEV)\n" + first["raw_content"]
    assert "status PENDING | promised_at 2029-12-30 | due_date 2030-01-05 | promised_by A (DEV)" in blocks[1]
    assert "due_date none" in blocks[2] and "unknown (DEV)" in blocks[3]
    assert blocks[4].endswith("Silent gap of 50.0h | message: see [E1]") and raws["E5"] == gap["raw_content"]
    assert blocks[5].endswith(lone["raw_content"])
    shared = [first, {**tracker("2030-01-05"), "event_id": first["event_id"]}]
    assert format_context(shared, "2030-02-01")[0].endswith("| message: see [E1]")


def test_build_ledger():
    made = datetime(2029, 12, 30, tzinfo=timezone.utc)
    def commitment(due, status):
        return {**tracker(due, status), "promised_at": made, "summary": f"Commitment ({status}): ship it"}
    rows = [row(), commitment("2030-01-31", "BROKEN"), commitment("2030-02-01", "PENDING"),
            commitment("2030-01-01", "KEPT"), commitment("N/A", "DELAYED"), commitment("2030-01-01", "PENDING")]
    ledger = build_ledger(rows, "2030-02-01")
    assert [p["evidence_ref"] for p in ledger] == ["E2", "E3", "E4", "E5", "E6"]
    assert [p["overdue"] for p in ledger] == [True, False, False, False, True], "due on the reference date is not late"
    assert ledger[0] == {"description": "ship it", "promised_by": "A (DEV)", "promised_at": made.isoformat(),
                         "due_date": "2030-01-31", "status": "BROKEN", "overdue": True, "evidence_ref": "E2"}
    assert ledger[3]["due_date"] is None


def test_schema():
    Report.model_validate(REPORT)
    assert "promises_ledger" not in Report.model_json_schema()["properties"], "the model must not write the ledger"
    bad = {**REPORT, "causal_timeline": [{"event_ref": "E1"}]}
    for broken in (bad, {k: v for k, v in REPORT.items() if k != "causal_timeline"}):
        try:
            Report.model_validate(broken)
        except ValidationError:
            continue
        raise AssertionError("invalid report accepted")


def test_resolve_aliases():
    ids = {"E1": "id-1", "E2": "id-2", "E3": "id-3"}
    report, unmapped = resolve_aliases(REPORT, ids)
    assert report["causal_timeline"][0]["event_id"] == "id-1"
    assert report["causal_timeline"][0]["event_ref"] == "E1"
    assert report["promises_ledger"][0]["event_id"] == "id-2"
    assert report["alias_map"] == ids and unmapped == ["E9"]
    assert "event_id" not in REPORT["causal_timeline"][0], "input mutated"
    for ref in ("E1, E2", "none", "E7"):
        step = {**REPORT["causal_timeline"][0], "event_ref": ref}
        report, unmapped = resolve_aliases({**REPORT, "causal_timeline": [step]}, ids)
        assert report["causal_timeline"][0]["event_id"] is None
        assert ref in unmapped, (ref, unmapped)


def test_unverified_quotes():
    raws = {"E1": "The  job\nfailed."}
    assert unverified_quotes(REPORT, raws) == []
    for quote in ("The job passed.", ""):
        assert unverified_quotes({"evidence_citations": [{"event_ref": "E1", "verbatim_quote": quote}]}, raws) == ["E1"]


def test_cached_vocabulary():
    calls = []
    real = investigator.embed_vocabulary, investigator.VOCAB_CACHE
    with tempfile.TemporaryDirectory() as folder:
        investigator.embed_vocabulary = lambda tags: calls.append(tags) or {t: [1.0] for t in tags}
        investigator.VOCAB_CACHE = Path(folder) / "cache"
        try:
            first = investigator.cached_vocabulary("P", ["b", "a"])
            assert investigator.cached_vocabulary("P", ["a", "b"]) == first == {"a": [1.0], "b": [1.0]}
            assert len(calls) == 1, "same tags embedded twice"
            investigator.cached_vocabulary("P", ["a", "b", "c"])
            investigator.cached_vocabulary("Q", ["a", "b"])
            assert len(calls) == 3
        finally:
            investigator.embed_vocabulary, investigator.VOCAB_CACHE = real


if __name__ == "__main__":
    for name, check in list(globals().items()):
        if name.startswith("test_"):
            check()
            print(f"ok {name}")
