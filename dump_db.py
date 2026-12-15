"""Copy the whole database to one file, or load that file into an empty database (no pg_dump needed).

python dump_db.py dump      write db_dump.json.gz from the database in .env
python dump_db.py restore   run schema.sql, then load db_dump.json.gz into the (new, empty) database in .env
"""
import gzip
import json
import sys

from db import ROOT, connect

FILE = ROOT / "db_dump.json.gz"
TABLES = ["projects", "actors", "actor_identities", "events", "commitments", "escalations"]  # parents first


def dump() -> None:
    with connect() as conn:
        data = {t: conn.execute(f"SELECT COALESCE(json_agg(t), '[]'::json) FROM {t} t").fetchone()[0] for t in TABLES}
    with gzip.open(FILE, "wt", encoding="utf-8") as f:
        json.dump(data, f)
    print({t: len(rows) for t, rows in data.items()}, "->", FILE.name, f"{FILE.stat().st_size // 1024} KB")


def restore() -> None:
    data = json.load(gzip.open(FILE, "rt", encoding="utf-8"))
    with connect() as conn:
        conn.execute((ROOT / "schema.sql").read_text(encoding="utf-8"))  # fails if the tables exist: use an empty database
        for t in TABLES:
            conn.execute(f"INSERT INTO {t} SELECT * FROM json_populate_recordset(NULL::{t}, %s::json)", [json.dumps(data[t])])
    print({t: len(rows) for t, rows in data.items()}, "restored")


if __name__ == "__main__":
    if sys.argv[1:] not in (["dump"], ["restore"]):
        raise SystemExit(__doc__)
    dump() if sys.argv[1] == "dump" else restore()
        