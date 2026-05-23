"""
database.py
PCB Defect Detection System — SQLite Database Module
Responsible: Section 4 (Database & Dashboard)

Handles:
- Database initialization and schema creation
- Inserting defect detection records
- Querying daily / weekly statistics
- Aggregating defect type distributions
"""

import sqlite3
import os
from datetime import datetime, date, timedelta
from typing import Optional


DB_PATH = os.path.join(os.path.dirname(__file__), "pcb_defects.db")


# ---------------------------------------------------------------------------
# Connection helper
# ---------------------------------------------------------------------------

def get_connection() -> sqlite3.Connection:
    """Return a thread-safe SQLite connection with row_factory set."""
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")   # better concurrent reads
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


# ---------------------------------------------------------------------------
# Schema creation
# ---------------------------------------------------------------------------

CREATE_DEFECT_TYPES = """
CREATE TABLE IF NOT EXISTS defect_types (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE,
    description TEXT,
    severity    INTEGER NOT NULL DEFAULT 1   -- 1=low  2=medium  3=high
);
"""

CREATE_DEFECT_LOGS = """
CREATE TABLE IF NOT EXISTS defect_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp   DATETIME NOT NULL DEFAULT (datetime('now')),
    defect_type TEXT     NOT NULL,
    confidence  REAL     NOT NULL,
    bbox_x      INTEGER,
    bbox_y      INTEGER,
    bbox_w      INTEGER,
    bbox_h      INTEGER,
    image_path  TEXT,
    camera_id   INTEGER  NOT NULL DEFAULT 1,
    FOREIGN KEY (defect_type) REFERENCES defect_types(name)
);
"""

CREATE_DAILY_STATS = """
CREATE TABLE IF NOT EXISTS daily_stats (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    date            DATE    NOT NULL UNIQUE,
    total_scanned   INTEGER NOT NULL DEFAULT 0,
    total_faulty    INTEGER NOT NULL DEFAULT 0,
    defect_rate     REAL    NOT NULL DEFAULT 0.0,
    avg_inference_ms REAL   NOT NULL DEFAULT 0.0
);
"""

CREATE_WEEKLY_STATS = """
CREATE TABLE IF NOT EXISTS weekly_stats (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    week_start          DATE NOT NULL,
    week_end            DATE NOT NULL,
    total_scanned       INTEGER NOT NULL DEFAULT 0,
    total_faulty        INTEGER NOT NULL DEFAULT 0,
    defect_rate         REAL    NOT NULL DEFAULT 0.0,
    most_common_defect  TEXT,
    UNIQUE(week_start, week_end)
);
"""

DEFAULT_DEFECT_TYPES = [
    ("Short Circuit",  "Unintended conductive path between traces",   3),
    ("Missing Hole",   "Drill hole absent or misaligned",              2),
    ("Spur",           "Extra copper protrusion from a trace",         2),
    ("Excess Copper",  "Residual copper left after etching",           2),
    ("Open Circuit",   "Break in a conductive path",                   3),
]


def init_db(db_path: Optional[str] = None) -> None:
    """
    Initialize the database: create tables and seed defect types.
    Safe to call multiple times (idempotent).
    """
    global DB_PATH
    if db_path:
        DB_PATH = db_path

    with get_connection() as conn:
        conn.execute(CREATE_DEFECT_TYPES)
        conn.execute(CREATE_DEFECT_LOGS)
        conn.execute(CREATE_DAILY_STATS)
        conn.execute(CREATE_WEEKLY_STATS)

        # Seed default defect types (ignore if already exist)
        conn.executemany(
            """
            INSERT OR IGNORE INTO defect_types (name, description, severity)
            VALUES (?, ?, ?)
            """,
            DEFAULT_DEFECT_TYPES,
        )
        conn.commit()
    print(f"[DB] Database initialized at: {DB_PATH}")


# ---------------------------------------------------------------------------
# Write operations
# ---------------------------------------------------------------------------

def log_defect(
    defect_type: str,
    confidence: float,
    bbox: tuple[int, int, int, int] | None = None,
    image_path: str | None = None,
    camera_id: int = 1,
    inference_ms: float = 0.0,
) -> int:
    """
    Insert one defect detection record.

    Parameters
    ----------
    defect_type  : Name matching a row in defect_types.name
    confidence   : Model confidence score  0.0 – 1.0
    bbox         : (x, y, width, height) bounding box in pixels, or None
    image_path   : Absolute path to the saved defect image
    camera_id    : Which camera captured the frame
    inference_ms : Model inference time in milliseconds

    Returns
    -------
    Row id of the newly inserted record.
    """
    x, y, w, h = bbox if bbox else (None, None, None, None)
    ts = datetime.now().isoformat(sep=" ", timespec="seconds")

    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO defect_logs
                (timestamp, defect_type, confidence, bbox_x, bbox_y, bbox_w, bbox_h,
                 image_path, camera_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ts, defect_type, confidence, x, y, w, h, image_path, camera_id),
        )
        conn.commit()
        row_id = cur.lastrowid

    # Update daily aggregates in the background
    _update_daily_stats(date.today(), inference_ms)
    return row_id


def log_scan(scanned_count: int = 1, inference_ms: float = 0.0) -> None:
    """
    Record that a board was scanned (even if no defect found).
    Call this for every frame/board processed.
    """
    _update_daily_stats(date.today(), inference_ms, scanned_delta=scanned_count)


def _update_daily_stats(
    target_date: date,
    inference_ms: float = 0.0,
    scanned_delta: int = 0,
) -> None:
    """Upsert the daily_stats row for target_date."""
    ds = str(target_date)
    with get_connection() as conn:
        # Ensure row exists
        conn.execute(
            "INSERT OR IGNORE INTO daily_stats (date) VALUES (?)", (ds,)
        )

        # Count today's faults from defect_logs
        row = conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM defect_logs
            WHERE date(timestamp) = ?
            """,
            (ds,),
        ).fetchone()
        faulty = row["cnt"] if row else 0

        # Running totals
        cur = conn.execute(
            "SELECT total_scanned, avg_inference_ms FROM daily_stats WHERE date = ?",
            (ds,),
        ).fetchone()
        prev_scanned = cur["total_scanned"] if cur else 0
        prev_avg_ms  = cur["avg_inference_ms"] if cur else 0.0

        new_scanned = prev_scanned + scanned_delta
        # Exponential moving average for inference time
        alpha = 0.1
        new_avg = (
            inference_ms
            if prev_avg_ms == 0
            else prev_avg_ms * (1 - alpha) + inference_ms * alpha
        )
        rate = (faulty / new_scanned * 100.0) if new_scanned > 0 else 0.0

        conn.execute(
            """
            UPDATE daily_stats
            SET total_scanned    = ?,
                total_faulty     = ?,
                defect_rate      = ?,
                avg_inference_ms = ?
            WHERE date = ?
            """,
            (new_scanned, faulty, round(rate, 2), round(new_avg, 2), ds),
        )
        conn.commit()


# ---------------------------------------------------------------------------
# Read operations — Dashboard queries
# ---------------------------------------------------------------------------

def get_daily_stats(target_date: Optional[date] = None) -> dict:
    """
    Return statistics for a single day.
    Defaults to today.
    """
    target_date = target_date or date.today()
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM daily_stats WHERE date = ?", (str(target_date),)
        ).fetchone()
    if row:
        return dict(row)
    return {
        "date": str(target_date),
        "total_scanned": 0,
        "total_faulty": 0,
        "defect_rate": 0.0,
        "avg_inference_ms": 0.0,
    }


def get_weekly_stats(week_start: Optional[date] = None) -> dict:
    """
    Compute and return stats for the 7-day window starting at week_start.
    Defaults to the most recent Monday.
    """
    if week_start is None:
        today = date.today()
        week_start = today - timedelta(days=today.weekday())   # Monday
    week_end = week_start + timedelta(days=6)

    ws, we = str(week_start), str(week_end)
    with get_connection() as conn:
        agg = conn.execute(
            """
            SELECT
                SUM(total_scanned)   AS total_scanned,
                SUM(total_faulty)    AS total_faulty,
                AVG(defect_rate)     AS avg_defect_rate,
                AVG(avg_inference_ms) AS avg_inference_ms
            FROM daily_stats
            WHERE date BETWEEN ? AND ?
            """,
            (ws, we),
        ).fetchone()

        top = conn.execute(
            """
            SELECT defect_type, COUNT(*) AS cnt
            FROM defect_logs
            WHERE date(timestamp) BETWEEN ? AND ?
            GROUP BY defect_type
            ORDER BY cnt DESC
            LIMIT 1
            """,
            (ws, we),
        ).fetchone()

    return {
        "week_start": ws,
        "week_end": we,
        "total_scanned": agg["total_scanned"] or 0,
        "total_faulty": agg["total_faulty"] or 0,
        "avg_defect_rate": round(agg["avg_defect_rate"] or 0, 2),
        "avg_inference_ms": round(agg["avg_inference_ms"] or 0, 2),
        "most_common_defect": top["defect_type"] if top else "N/A",
    }


def get_daily_series(days: int = 7) -> list[dict]:
    """
    Return daily stats for the last N days (for the bar chart).
    """
    since = date.today() - timedelta(days=days - 1)
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT date, total_scanned, total_faulty, defect_rate, avg_inference_ms
            FROM daily_stats
            WHERE date >= ?
            ORDER BY date ASC
            """,
            (str(since),),
        ).fetchall()
    return [dict(r) for r in rows]


def get_defect_type_distribution(days: int = 7) -> list[dict]:
    """
    Return per-type counts for the last N days (for the pie/donut chart).
    """
    since = date.today() - timedelta(days=days - 1)
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT defect_type, COUNT(*) AS count
            FROM defect_logs
            WHERE date(timestamp) >= ?
            GROUP BY defect_type
            ORDER BY count DESC
            """,
            (str(since),),
        ).fetchall()
    return [dict(r) for r in rows]


def get_recent_logs(limit: int = 50) -> list[dict]:
    """
    Return the most recent defect log entries (for the live log table).
    """
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, timestamp, defect_type, confidence,
                   bbox_x, bbox_y, bbox_w, bbox_h, image_path, camera_id
            FROM defect_logs
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_monthly_summary(year: int, month: int) -> dict:
    """
    Aggregate stats for an entire calendar month.
    """
    from calendar import monthrange
    _, last_day = monthrange(year, month)
    start = f"{year:04d}-{month:02d}-01"
    end   = f"{year:04d}-{month:02d}-{last_day:02d}"

    with get_connection() as conn:
        agg = conn.execute(
            """
            SELECT SUM(total_scanned) AS ts, SUM(total_faulty) AS tf
            FROM daily_stats WHERE date BETWEEN ? AND ?
            """,
            (start, end),
        ).fetchone()

    total_scanned = agg["ts"] or 0
    total_faulty  = agg["tf"] or 0
    rate = (total_faulty / total_scanned * 100) if total_scanned else 0.0
    return {
        "year": year,
        "month": month,
        "total_scanned": total_scanned,
        "total_faulty": total_faulty,
        "defect_rate": round(rate, 2),
    }
