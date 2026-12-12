"""schema.sql rebuilds the database: build a throwaway one, compare its catalog with the live one, load the seed.
Needs CREATEDB. Only ever creates and drops its own investigator_schema_test_* database.
python test/test_schema.py (or pytest)."""
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import psycopg  # noqa: E402

import seed_v2  # noqa: E402
from db import ENV, ROOT, connect  # noqa: E402

CATALOG = {
    "columns": "SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull, "
               "pg_get_expr(d.adbin, d.adrelid) FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
               "LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum "
               "WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped",
    "constraints": "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) FROM pg_constraint "
                   "WHERE connamespace = 'public'::regnamespace",
    "indexes": "SELECT indexdef FROM pg_indexes WHERE schemaname = 'public'",
    "triggers": "SELECT pg_get_triggerdef(oid) FROM pg_trigger WHERE NOT tgisinternal",
    "functions": "SELECT proname, regexp_replace(prosrc, '\\s+', ' ', 'g') FROM pg_proc p "
                 "WHERE pronamespace = 'public'::regnamespace "
                 "AND NOT EXISTS (SELECT 1 FROM pg_depend WHERE objid = p.oid AND deptype = 'e')",
    "extensions": "SELECT extname FROM pg_extension",
}


def catalog(conn) -> dict:
    return {name: sorted(map(str, conn.execute(sql).fetchall())) for name, sql in CATALOG.items()}


def server(dbname: str, **options):
    return psycopg.connect(host=ENV["DB_HOST"], port=ENV["DB_PORT"], dbname=dbname, user=ENV["DB_USER"],
                           password=ENV["DB_PASSWORD"], **options)


def test_schema_sql_rebuilds_the_database():
    name = f"investigator_schema_test_{uuid.uuid4().hex[:8]}"
    with server(ENV["DB_NAME"], autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
        try:
            with server(name) as fresh:
                fresh.execute((ROOT / "schema.sql").read_text(encoding="utf-8"))
            with server(name) as fresh, connect() as live:
                built, wanted = catalog(fresh), catalog(live)
                for part in CATALOG:
                    assert built[part] == wanted[part], (part, sorted(set(built[part]) ^ set(wanted[part])))

            real = seed_v2.connect
            seed_v2.connect = lambda: server(name)
            try:
                seed_v2.main()  # asserts its own row counts; twice, since a reload must also work
                seed_v2.main()
            finally:
                seed_v2.connect = real
            with server(name) as fresh:
                before, = fresh.execute("SELECT max(updated_at) FROM projects").fetchone()
                fresh.commit()
                after, = fresh.execute("UPDATE projects SET status = status RETURNING updated_at").fetchone()
                assert after > before, "updated_at trigger did not fire"
        finally:
            admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')


if __name__ == "__main__":
    test_schema_sql_rebuilds_the_database()
    print("ok test_schema_sql_rebuilds_the_database")
