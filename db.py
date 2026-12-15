"""Shared .env loading and DB connection."""
import os
from pathlib import Path
import psycopg

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "investigator_test_data_v2" / "investigator_test_data_v2"
_file = ROOT / ".env"  # a host has no .env file: its settings are real environment variables, which win
ENV = {k.strip(): v.strip().strip("\"'") for k, v in
       (line.split("=", 1) for line in (_file.read_text(encoding="utf-8-sig").splitlines() if _file.exists() else [])
        if "=" in line and not line.lstrip().startswith("#"))}
ENV.update(os.environ)


def connect():
    return psycopg.connect(host=ENV["DB_HOST"], port=ENV["DB_PORT"], dbname=ENV["DB_NAME"],
                           user=ENV["DB_USER"], password=ENV["DB_PASSWORD"])
