"""
stats_engine.py
PCB Defect Detection System — Statistics & Report Engine (Section 4)

Responsible for:
- Computing weekly and monthly aggregates
- Generating human-readable summary reports
- Exporting stats as CSV for further analysis
- Providing data-ready dicts consumed by dashboard_widget.py

Called by:
  - DashboardWidget (auto-refresh)
  - Main app (end-of-shift report button)
  - Any future REST API layer
"""

import csv
import io
import sqlite3
from datetime import date, timedelta
from typing import Optional

import database as db


# ---------------------------------------------------------------------------
# Aggregate helpers
# ---------------------------------------------------------------------------

def compute_weekly_report(week_start: Optional[date] = None) -> dict:
    """
    Build a comprehensive weekly report dict.

    Returns
    -------
    {
        "period":            "2025-01-06 – 2025-01-12",
        "total_scanned":     1248,
        "total_faulty":      187,
        "defect_rate":       15.0,
        "avg_inference_ms":  33.8,
        "most_common_defect":"Short Circuit",
        "daily_breakdown":   [ {date, scanned, faulty, rate}, ... ],
        "type_breakdown":    [ {defect_type, count, pct}, ... ],
        "trend":             "↑ worse" | "↓ better" | "→ stable",
    }
    """
    if week_start is None:
        today = date.today()
        week_start = today - timedelta(days=today.weekday())
    week_end = week_start + timedelta(days=6)

    stats   = db.get_weekly_stats(week_start)
    daily   = db.get_daily_series(days=7)
    types   = db.get_defect_type_distribution(days=7)

    total = stats["total_faulty"]
    type_breakdown = []
    for t in types:
        pct = round(t["count"] / total * 100, 1) if total else 0.0
        type_breakdown.append({**t, "pct": pct})

    # Trend: compare this week vs previous week
    prev_start = week_start - timedelta(days=7)
    prev_stats = db.get_weekly_stats(prev_start)
    prev_rate  = prev_stats["avg_defect_rate"]
    curr_rate  = stats["avg_defect_rate"]
    delta = curr_rate - prev_rate
    if abs(delta) < 0.5:
        trend = "→ stable"
    elif delta > 0:
        trend = f"↑ worse  (+{delta:.1f}%)"
    else:
        trend = f"↓ better  ({delta:.1f}%)"

    return {
        "period":            f"{week_start} – {week_end}",
        "total_scanned":     stats["total_scanned"],
        "total_faulty":      stats["total_faulty"],
        "defect_rate":       stats["avg_defect_rate"],
        "avg_inference_ms":  stats["avg_inference_ms"],
        "most_common_defect": stats["most_common_defect"],
        "daily_breakdown":   daily,
        "type_breakdown":    type_breakdown,
        "trend":             trend,
    }


def compute_monthly_report(year: int, month: int) -> dict:
    """
    Build a comprehensive monthly report dict.
    Includes per-week breakdown and top defect type each week.
    """
    from calendar import monthrange
    _, last_day = monthrange(year, month)

    monthly = db.get_monthly_summary(year, month)

    # Per-week breakdown within the month
    first_day = date(year, month, 1)
    weeks = []
    cursor = first_day - timedelta(days=first_day.weekday())  # align to Monday
    while cursor <= date(year, month, last_day):
        ws = db.get_weekly_stats(cursor)
        if ws["total_scanned"] > 0:
            weeks.append(ws)
        cursor += timedelta(days=7)

    return {
        "period":         f"{year}-{month:02d}",
        "total_scanned":  monthly["total_scanned"],
        "total_faulty":   monthly["total_faulty"],
        "defect_rate":    monthly["defect_rate"],
        "weeks":          weeks,
    }


# ---------------------------------------------------------------------------
# Report text generator
# ---------------------------------------------------------------------------

def generate_text_report(week_start: Optional[date] = None) -> str:
    """
    Return a plain-text weekly summary report.
    Can be printed to console, emailed, or saved as .txt.
    """
    r = compute_weekly_report(week_start)

    lines = [
        "=" * 58,
        "  PCB DEFECT DETECTION — WEEKLY SUMMARY REPORT",
        f"  Period : {r['period']}",
        "=" * 58,
        "",
        f"  Total boards scanned  : {r['total_scanned']:>8,}",
        f"  Total faulty boards   : {r['total_faulty']:>8,}",
        f"  Overall defect rate   : {r['defect_rate']:>7.1f}%",
        f"  Avg inference time    : {r['avg_inference_ms']:>6.1f} ms",
        f"  Most common defect    : {r['most_common_defect']}",
        f"  Week-over-week trend  : {r['trend']}",
        "",
        "  Defect Type Breakdown",
        "  " + "-" * 40,
    ]

    for t in r["type_breakdown"]:
        bar_len = int(t["pct"] / 2)
        bar = "█" * bar_len
        lines.append(
            f"  {t['defect_type']:<18} {t['count']:>4}  ({t['pct']:>5.1f}%)  {bar}"
        )

    lines += [
        "",
        "  Daily Breakdown",
        "  " + "-" * 40,
        f"  {'Date':<12} {'Scanned':>8} {'Faulty':>7} {'Rate':>7}  {'Inf(ms)':>8}",
    ]

    for d in r["daily_breakdown"]:
        lines.append(
            f"  {d['date']:<12} {d['total_scanned']:>8,} "
            f"{d['total_faulty']:>7,} {d['defect_rate']:>6.1f}%  "
            f"{d['avg_inference_ms']:>7.1f}"
        )

    lines += ["", "=" * 58]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CSV export
# ---------------------------------------------------------------------------

def export_defect_logs_csv(days: int = 7) -> str:
    """
    Return a CSV string of defect_logs for the last N days.
    Can be saved to disk or attached to an email.
    """
    logs = db.get_recent_logs(limit=10_000)
    if not logs:
        return "id,timestamp,defect_type,confidence,bbox,image_path,camera_id\n"

    output = io.StringIO()
    writer = csv.DictWriter(
        output,
        fieldnames=["id", "timestamp", "defect_type", "confidence",
                    "bbox_x", "bbox_y", "bbox_w", "bbox_h",
                    "image_path", "camera_id"],
        extrasaction="ignore",
    )
    writer.writeheader()
    writer.writerows(logs)
    return output.getvalue()


def export_daily_stats_csv(days: int = 30) -> str:
    """Return a CSV string of daily_stats for the last N days."""
    series = db.get_daily_series(days=days)
    if not series:
        return "date,total_scanned,total_faulty,defect_rate,avg_inference_ms\n"

    output = io.StringIO()
    writer = csv.DictWriter(
        output,
        fieldnames=["date", "total_scanned", "total_faulty",
                    "defect_rate", "avg_inference_ms"],
    )
    writer.writeheader()
    writer.writerows(series)
    return output.getvalue()


# ---------------------------------------------------------------------------
# Quick CLI test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    db.init_db()
    print(generate_text_report())

    print("\n--- Weekly report dict ---")
    import json, pprint
    r = compute_weekly_report()
    # Remove nested lists for compact print
    r_compact = {k: v for k, v in r.items()
                 if k not in ("daily_breakdown", "type_breakdown")}
    pprint.pprint(r_compact)

    print("\n--- CSV (daily stats, last 7 days) ---")
    print(export_daily_stats_csv(days=7))
