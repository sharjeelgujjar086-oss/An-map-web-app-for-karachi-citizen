"""
SQLite persistence layer for KarachiMove (Python).
Stores community road/traffic/flood/safety reports and official notices locally
in `karachimove.db` with zero external database setup required.
"""

from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Any, Optional

DB_PATH = Path(__file__).resolve().parent / "karachimove.db"

ALLOWED_COLLECTIONS = {"road", "flood", "safety"}


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """Create tables if they do not exist."""
    with get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                collection TEXT NOT NULL,
                category TEXT NOT NULL,
                location TEXT NOT NULL,
                area TEXT NOT NULL,
                description TEXT NOT NULL,
                severity TEXT DEFAULT 'medium',
                lat REAL,
                lng REAL,
                source TEXT NOT NULL DEFAULT 'Community submission',
                verification_status TEXT NOT NULL DEFAULT 'unverified',
                reporter_name TEXT DEFAULT 'Anonymous commuter',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS official_notices (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL,
                title TEXT NOT NULL,
                area TEXT NOT NULL,
                description TEXT NOT NULL,
                source TEXT NOT NULL,
                publication_date TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


def list_reports(collection: Optional[str] = None, category: Optional[str] = None) -> list[dict[str, Any]]:
    query = "SELECT * FROM reports WHERE 1=1"
    params: list[Any] = []
    if collection in ALLOWED_COLLECTIONS:
        query += " AND collection = ?"
        params.append(collection)
    if category and category != "all":
        query += " AND category = ?"
        params.append(category)
    query += " ORDER BY id DESC LIMIT 100"

    with get_connection() as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]


def create_report(payload: dict[str, Any]) -> dict[str, Any]:
    collection = str(payload.get("collection", "road")).strip().lower()
    if collection not in ALLOWED_COLLECTIONS:
        raise ValueError("Invalid report collection.")

    category = str(payload.get("category", "")).strip()[:50]
    location = str(payload.get("location", "")).strip()[:160]
    area = str(payload.get("area", "Karachi")).strip()[:100] or "Karachi"
    description = str(payload.get("description", "")).strip()[:600]
    severity = str(payload.get("severity", "medium")).strip().lower()
    if severity not in {"low", "medium", "high"}:
        severity = "medium"
    reporter_name = str(payload.get("reporterName", "Anonymous commuter")).strip()[:80] or "Anonymous commuter"
    source = str(payload.get("source", "Community submission")).strip()[:120] or "Community submission"

    if not category or not location or not description:
        raise ValueError("Category, location, and description are required.")

    lat = payload.get("lat")
    lng = payload.get("lng")
    try:
        lat_val = float(lat) if lat not in (None, "") else None
        lng_val = float(lng) if lng not in (None, "") else None
    except (TypeError, ValueError):
        lat_val = None
        lng_val = None

    created_at = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO reports
              (collection, category, location, area, description, severity, lat, lng, source, verification_status, reporter_name, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'unverified', ?, ?)
            """,
            (collection, category, location, area, description, severity, lat_val, lng_val, source, reporter_name, created_at),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM reports WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def delete_report(report_id: int) -> bool:
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM reports WHERE id = ?", (report_id,))
        conn.commit()
        return cur.rowcount > 0


def list_notices(category: Optional[str] = None) -> list[dict[str, Any]]:
    query = "SELECT * FROM official_notices WHERE 1=1"
    params: list[Any] = []
    if category and category != "all":
        query += " AND category = ?"
        params.append(category)
    query += " ORDER BY id DESC LIMIT 50"

    with get_connection() as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]


def get_report_counts() -> dict[str, int]:
    with get_connection() as conn:
        total = conn.execute("SELECT COUNT(*) FROM reports").fetchone()[0]
        road = conn.execute("SELECT COUNT(*) FROM reports WHERE collection = 'road'").fetchone()[0]
        flood = conn.execute("SELECT COUNT(*) FROM reports WHERE collection = 'flood'").fetchone()[0]
        safety = conn.execute("SELECT COUNT(*) FROM reports WHERE collection = 'safety'").fetchone()[0]
        notices = conn.execute("SELECT COUNT(*) FROM official_notices").fetchone()[0]
    return {"total": total, "road": road, "flood": flood, "safety": safety, "notices": notices}
