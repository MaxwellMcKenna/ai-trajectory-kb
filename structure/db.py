"""SQLite connection + schema init + meta bookkeeping. No external deps."""
from __future__ import annotations
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_config() -> dict:
    with open(ROOT / "config.yaml") as f:
        return yaml.safe_load(f)


def db_path() -> Path:
    cfg = load_config()
    p = ROOT / cfg["paths"]["sqlite"]
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(db_path())
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    schema = (ROOT / "structure" / "schema.sql").read_text()
    with connect() as conn:
        conn.executescript(schema)
    print(f"[db] schema applied -> {db_path()}")


def set_meta(key: str, value: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO meta(key,value,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, value, datetime.now(timezone.utc).isoformat(timespec="seconds")),
        )


def get_meta(key: str) -> str | None:
    with connect() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def snake(name: str) -> str:
    """Sanitize a CSV header to a snake_case SQL-safe identifier."""
    s = name.strip().lower()
    s = s.replace("%", "pct").replace("&", "and")
    s = re.sub(r"[^\w]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    return s


if __name__ == "__main__":
    init_db()
