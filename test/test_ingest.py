"""Self-check for the deterministic part of ingest.py (no model, no DB). python test/test_ingest.py"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db import DATA  # noqa: E402
from ingest import ProjectPass2Result, due_date, guard, parse_ts, prepare, strip_quotes  # noqa: E402

raw = [json.loads(line) for line in (DATA / "raw_inputs" / "raw_inputs.jsonl").read_text(encoding="utf-8").splitlines()]
events = prepare(raw)
assert len(raw) == 483 and len(events) == 448, len(events)
assert sum("merged_message_ids" in e["source_raw"] for e in events) == 14
assert not any("merged_message_ids" in r["source_raw"] for r in raw), "prepare() mutated its input"
assert strip_quotes("New.\n\nOn Monday, A wrote:\n> I promise Friday") == "New."
assert due_date("2026-12-04", "2026-11-01T00:00:00Z").isoformat() == "2026-12-04T16:59:00+00:00"
assert due_date("2026-12-04T00:00:00Z", "2026-11-01T00:00:00Z").hour == 16
assert due_date("soon", "2026-11-01T00:00:00Z") is None
assert due_date("2026-10-01", "2026-11-01T00:00:00Z") is None
times = [parse_ts(f"2026-11-0{d}T00:00:00Z") for d in (1, 2, 3)]
links = [(1, 0), (2, 5), (0, 1), (1, 1), (2, -1)]  # only the first is valid
res = [(0, "KEPT", 2), (1, "KEPT", 0), (2, "BROKEN", None), (3, "BROKEN", None), (4, "DELAYED", None), (9, "KEPT", 2)]
parents, resolved = guard(
    ProjectPass2Result(parent_links=[{"child_idx": c, "parent_idx": p} for c, p in links],
                       commitment_resolutions=[{"commitment_idx": c, "status": s, "resolution_idx": i}
                                               for c, s, i in res]),
    times, [(0, None), (1, None), (0, times[1]), (0, parse_ts("2027-01-01T00:00:00Z")), (0, times[1])])
assert parents == {1: 0}, parents
assert resolved == {0: ("KEPT", 2), 2: ("BROKEN", None)}, resolved
only_links = ProjectPass2Result(parent_links=[{"child_idx": 2, "parent_idx": 1}, {"child_idx": 1, "parent_idx": 0}],
                                commitment_resolutions=[])
assert guard(only_links, times, [], {2: 0})[0] == {2: 0, 1: 0}, "pass 1 link must win, pass 2 fills the rest"
assert guard(only_links, times, [], {1: 2})[0] == {2: 1, 1: 0}, "an invalid pass 1 link is replaced"
print("OK")
