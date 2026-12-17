"""Shared .env loading, database connection and business time zone."""
import os
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
from psycopg.types.datetime import TimestamptzLoader

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "investigator_test_data_v2" / "investigator_test_data_v2"
_file = ROOT / ".env"  # a host has no .env file: its settings are real environment variables, which win
ENV = {k.strip(): v.strip().strip("\"'") for k, v in
       (line.split("=", 1) for line in (_file.read_text(encoding="utf-8-sig").splitlines() if _file.exists() else [])
        if "=" in line and not line.lstrip().startswith("#"))}
ENV.update(os.environ)
LOCAL = ZoneInfo("Asia/Ho_Chi_Minh")  # GMT+7: the one zone for every date and time the app shows or judges by


class LocalTime(TimestamptzLoader):
    """Timestamps in LOCAL whatever the server's zone is. Neon's pooler ignores a zone set by the client."""
    def load(self, data):
        return super().load(data).astimezone(LOCAL)


def connect():
    conn = psycopg.connect(host=ENV["DB_HOST"], port=ENV["DB_PORT"], dbname=ENV["DB_NAME"],
                           user=ENV["DB_USER"], password=ENV["DB_PASSWORD"])
    conn.adapters.register_loader("timestamptz", LocalTime)
    return conn


def end_of_day(day: date) -> datetime:
    """When something due on that day is due."""
    return datetime(day.year, day.month, day.day, 23, 59, tzinfo=LOCAL)


def local_day(value: str) -> str:
    """YYYY-MM-DD of an ISO timestamp in LOCAL. A plain date stays as it is."""
    return value if len(value) == 10 else datetime.fromisoformat(value).astimezone(LOCAL).date().isoformat()
