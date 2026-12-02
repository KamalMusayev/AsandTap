"""Top downtime events (production-log columns only) - used for clarification suggestions and report incidents."""
from __future__ import annotations

import re

from backend.analytics import policy
from backend.analytics.db import AnalyticsDB
from backend.analytics.metrics import AnalyticsAccessDenied, LINE_RE, DATE_RE

COLUMNS = {("downtime_events", c) for c in ("downtime_id", "date", "line_id", "duration_min", "stop_class")}


def top_events(db: AnalyticsDB, role: str, date_from: str, date_to: str, lines: list[str] | None = None,
               n: int = 5, unplanned_only: bool = True) -> list[dict]:
    missing = policy.missing_access(role, COLUMNS)
    if missing:
        raise AnalyticsAccessDenied(missing)
    if not (DATE_RE.match(date_from) and DATE_RE.match(date_to)) or not all(LINE_RE.match(x) for x in lines or []):
        raise ValueError("invalid event filter")
    n = max(1, min(int(n), 20))
    sql = ("SELECT downtime_id, date, line_id, CAST(duration_min AS INTEGER), stop_class FROM downtime_events "
           "WHERE date BETWEEN ? AND ?")
    p: list = [date_from, date_to]
    if lines:
        sql += f" AND line_id IN ({','.join('?' * len(lines))})"
        p += lines
    if unplanned_only:
        sql += " AND stop_class='unplanned'"
    sql += " ORDER BY CAST(duration_min AS INTEGER) DESC, date, downtime_id LIMIT ?"
    p.append(n)
    _, rows = db.execute(sql, tuple(p), COLUMNS)
    return [{"downtime_id": r[0], "date": r[1], "line_id": r[2], "duration_min": r[3], "stop_class": r[4]} for r in rows]


def count_events(db: AnalyticsDB, role: str, date_from: str, date_to: str, lines: list[str] | None = None, unplanned_only: bool = True) -> int:
    """Exact number of events in scope (SQL COUNT), independent of any display limit."""
    missing = policy.missing_access(role, COLUMNS)
    if missing:
        raise AnalyticsAccessDenied(missing)
    if not (DATE_RE.match(date_from) and DATE_RE.match(date_to)) or not all(LINE_RE.match(x) for x in lines or []):
        raise ValueError("invalid event filter")
    sql = "SELECT COUNT(*) FROM downtime_events WHERE date BETWEEN ? AND ?"
    p: list = [date_from, date_to]
    if lines:
        sql += f" AND line_id IN ({','.join('?' * len(lines))})"
        p += lines
    if unplanned_only:
        sql += " AND stop_class='unplanned'"
    _, rows = db.execute(sql, tuple(p), COLUMNS)
    return int(rows[0][0])


WO_COLUMNS = COLUMNS | {("downtime_events", "work_order_id")}


def linked_work_orders(db: AnalyticsDB, role: str, downtime_ids: list[str]) -> dict[str, str]:
    """Verified downtime -> work-order links (maintenance column; only for roles that may read it)."""
    ids = [i for i in dict.fromkeys(downtime_ids) if re.fullmatch(r"DT-\d{8}-\d{2}", i)][:12]
    if not ids or policy.missing_access(role, WO_COLUMNS):
        return {}
    sql = f"SELECT downtime_id, work_order_id FROM downtime_events WHERE downtime_id IN ({','.join('?' * len(ids))})"
    _, rows = db.execute(sql, tuple(ids), WO_COLUMNS)
    return {r[0]: r[1] for r in rows if r[1]}
