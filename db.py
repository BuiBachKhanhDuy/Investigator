"""Shared .env loading and DB connection."""
from pathlib import Path
import psycopg

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "investigator_test_data_v2" / "investigator_test_data_v2"
ENV = {k.strip(): v.strip().strip("\"'") for k, v in
       (line.split("=", 1) for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines()
        if "=" in line and not line.lstrip().startswith("#"))}


def connect():
    return psycopg.connect(host=ENV["DB_HOST"], port=ENV["DB_PORT"], dbname=ENV["DB_NAME"],
                           user=ENV["DB_USER"], password=ENV["DB_PASSWORD"])
