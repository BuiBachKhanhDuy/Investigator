"""Live check of the promise prompt on messages that are not in the dataset (spends API quota; cached after one run).
python test/test_promises_live.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ingest import PROMISE_PROMPT, Promises, call_model, guard_promises, parse_ts  # noqa: E402

PEOPLE = {"Nina Roos": "PM", "Omar Haddad": "DEV", "Lena Vogt": "QA", "Piet Jansen": "CLIENT"}
MESSAGES = [  # time, channel, author, text
    ("2026-11-02 09:00", "EMAIL", "Piet Jansen", "Hi Nina, I will send you a sample stock export by 4 November."),
    ("2026-11-03 10:00", "MEETING_NOTE", "Nina Roos",
     "Meeting: Sprint planning\n- Omar will deliver the barcode import by 12 November.\n"
     "- Lena will write the regression checklist by 13 November.\n- Nina to book the meeting room."),
    ("2026-11-04 11:00", "EMAIL", "Piet Jansen", "Here is the sample stock export, as promised."),
    ("2026-11-06 09:30", "CHAT", "Omar Haddad", "Can someone send me the warehouse layout?"),
    ("2026-11-09 16:00", "CHAT", "Nina Roos", "Reminder: Omar's barcode import is due on the 12th."),
    ("2026-11-12 17:00", "CHAT", "Omar Haddad",
     "I won't make today with the barcode import. I'll have it done by 19 November."),
    ("2026-11-13 12:00", "CHAT", "Lena Vogt", "Regression checklist is done and uploaded."),
]
# (message, promiser, due day, status). A passed date with nothing after it may be recorded PENDING (the app shows it
# as Overdue, and the dataset's own answer key does the same) or BROKEN; both are read as BROKEN here.
EXPECTED = {
    ("E1", "Piet Jansen", "2026-11-04", "KEPT"),
    ("E2", "Omar Haddad", "2026-11-12", "DELAYED"),
    ("E2", "Lena Vogt", "2026-11-13", "KEPT"),
    ("E6", "Omar Haddad", "2026-11-19", "BROKEN"),
}


def main() -> None:
    user = ("PEOPLE\n" + "\n".join(f"{n} ({r})" for n, r in PEOPLE.items()) + "\n\nMESSAGES\n"
            + "\n\n".join(f"[E{i}] {at} | {ch} | {who}\n{text}" for i, (at, ch, who, text) in enumerate(MESSAGES, 1))
            + "\n\nReference date: 2026-12-10")
    found = call_model(PROMISE_PROMPT, user, Promises).promises
    messages = [(f"E{i}", parse_ts(at.replace(" ", "T") + ":00Z")) for i, (at, *_) in enumerate(MESSAGES, 1)]
    rows = guard_promises(found, messages, {name: name for name in PEOPLE})
    got = {(r["source_event_id"], r["promised_by"], r["due_date"] and r["due_date"].date().isoformat(),
            "BROKEN" if r["source_event_id"] == "E6" and r["status"] == "PENDING" else r["status"]) for r in rows}
    for item in sorted(got | EXPECTED, key=str):
        print("ok     " if item in got and item in EXPECTED else "MISSING" if item in EXPECTED else "EXTRA  ", item)
    assert got == EXPECTED, f"{len(EXPECTED - got)} missing, {len(got - EXPECTED)} extra"


if __name__ == "__main__":
    main()
