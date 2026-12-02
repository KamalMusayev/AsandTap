"""Allowlisted analytical metrics: fixed SQL templates + bound parameters. No free-form SQL."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from backend.analytics import policy
from backend.analytics.db import AnalyticsDB
from backend.analytics.schemas import (AnalyticsResult, ChartPoint, ChartSeries, ChartSpec, DataTable,
                                       MetricValue, Period)
from backend.ingestion.ids import stable_id

DB_NAME = "factory_analytics.sqlite"
LINE_RE = re.compile(r"^BL-0[1-9]$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_SPAN_DAYS = 400
MAX_REFS = 60


class AnalyticsAccessDenied(PermissionError):
    def __init__(self, departments: list[str]):
        super().__init__(f"role lacks access to: {', '.join(departments)}")
        self.departments = departments


class AnalyticsRequestError(ValueError):
    pass


@dataclass
class MetricRequest:
    metric: str
    date_from: str
    date_to: str
    lines: list[str] = field(default_factory=list)
    period_defaulted: bool = False
    period_label: str = ""
    assumptions: list[str] = field(default_factory=list)


def validate_request(r: MetricRequest) -> None:
    if r.metric not in METRICS:
        raise AnalyticsRequestError(f"unknown metric {r.metric}")
    if not (DATE_RE.match(r.date_from) and DATE_RE.match(r.date_to)):
        raise AnalyticsRequestError("dates must be YYYY-MM-DD")
    try:
        a, b = date.fromisoformat(r.date_from), date.fromisoformat(r.date_to)
    except ValueError as e:
        raise AnalyticsRequestError(f"invalid date: {e}") from e
    if a > b:
        raise AnalyticsRequestError("date_from is after date_to")
    if (b - a).days > MAX_SPAN_DAYS:
        raise AnalyticsRequestError(f"period longer than {MAX_SPAN_DAYS} days")
    for ln in r.lines:
        if not LINE_RE.match(ln):
            raise AnalyticsRequestError(f"invalid line id {ln!r}")


def _where(r: MetricRequest, date_col="date", line_col="line_id") -> tuple[str, list]:
    sql = f"{date_col} BETWEEN ? AND ?"
    params: list = [r.date_from, r.date_to]
    if r.lines:
        sql += f" AND {line_col} IN ({','.join('?' * len(r.lines))})"
        params += r.lines
    return sql, params


@dataclass
class Metric:
    id: str
    title: str
    definition: str
    columns: set[tuple[str, str]]
    run: object  # callable(db, req) -> dict


def _cols(table, *names):
    return {(table, n) for n in names}


# ---------------------------------------------------------------------------- downtime by line
def _downtime_by_line(db: AnalyticsDB, r: MetricRequest, allowed):
    w, p = _where(r)
    sql_ev = ("SELECT line_id, COUNT(*), "
              "SUM(CASE WHEN stop_class='unplanned' THEN CAST(duration_min AS INTEGER) ELSE 0 END), "
              "SUM(CASE WHEN stop_class='planned' THEN CAST(duration_min AS INTEGER) ELSE 0 END), "
              "SUM(CAST(duration_min AS INTEGER)), GROUP_CONCAT(downtime_id) "
              f"FROM downtime_events WHERE {w} GROUP BY line_id")
    _, ev = db.execute(sql_ev, tuple(p), allowed)
    sql_pd = ("SELECT line_id, SUM(CAST(unplanned_stop_minutes AS INTEGER)), SUM(CAST(planned_stop_minutes AS INTEGER)) "
              f"FROM production_daily WHERE {w} GROUP BY line_id")
    _, pdy = db.execute(sql_pd, tuple(p), allowed)
    by = {row[0]: {"events": row[1], "unplanned": row[2] or 0, "planned": row[3] or 0, "total": row[4] or 0,
                   "refs": (row[5] or "").split(",")} for row in ev}
    for ln, _u, _p in pdy:   # lines without any event still appear with zeros
        by.setdefault(ln, {"events": 0, "unplanned": 0, "planned": 0, "total": 0, "refs": []})
    caveats = []
    for ln, u, pl in pdy:
        if (by[ln]["unplanned"], by[ln]["planned"]) != (u or 0, pl or 0):
            caveats.append(f"{ln}: hadisə cədvəli ({by[ln]['unplanned']}/{by[ln]['planned']}) ilə gündəlik istehsal "
                           f"cədvəli ({u}/{pl}) uyğun gəlmir")
    order = sorted(by, key=lambda k: (-by[k]["unplanned"], k))
    rows = [[k, by[k]["events"], by[k]["unplanned"], by[k]["planned"], by[k]["total"]] for k in order]
    metrics, summary = [], {}
    for k in order:
        for key, label in (("unplanned", "Plansız dayanma"), ("planned", "Planlı dayanma"), ("total", "Cəmi dayanma")):
            metrics.append(MetricValue(key=f"{key}_min", label=label, value=by[k][key], unit="dəq", group=k))
    if by and any(by[k]["total"] for k in by):
        top_u = sorted(by, key=lambda k: (-by[k]["unplanned"], k))
        top_t = sorted(by, key=lambda k: (-by[k]["total"], k))
        summary = {"ranking_unplanned": [{"line": k, "minutes": by[k]["unplanned"]} for k in top_u],
                   "ranking_total": [{"line": k, "minutes": by[k]["total"]} for k in top_t],
                   "leader_unplanned": top_u[0], "leader_total": top_t[0],
                   "total_unplanned_min": sum(v["unplanned"] for v in by.values()),
                   "total_planned_min": sum(v["planned"] for v in by.values()),
                   "total_min": sum(v["total"] for v in by.values())}
        if top_u[0] != top_t[0]:
            caveats.append(f"Plansız dayanma üzrə lider {top_u[0]} ({by[top_u[0]]['unplanned']} dəq), planlı dayanma "
                           f"daxil cəmi üzrə lider {top_t[0]} ({by[top_t[0]]['total']} dəq): sıralama dayanma "
                           "tərifindən asılıdır.")
        if len(top_u) > 1 and by[top_u[0]]["unplanned"] == by[top_u[1]]["unplanned"]:
            caveats.append("Plansız dayanmada bərabərlik var; lider birmənalı deyil.")
    refs = [x for k in order for x in by[k]["refs"] if x]
    chart = ChartSpec(chart_id="", type="bar", title="Xətlər üzrə dayanma müddəti", x_label="İstehsal xətti",
                      y_label="Dayanma (dəq)", unit="dəq", stacked=True, series=[
                          ChartSeries(name="Plansız", data=[ChartPoint(x=k, y=by[k]["unplanned"]) for k in order]),
                          ChartSeries(name="Planlı", data=[ChartPoint(x=k, y=by[k]["planned"]) for k in order])])
    return dict(table=DataTable(columns=["line_id", "events", "unplanned_min", "planned_min", "total_min"], rows=rows),
                metrics=metrics, summary=summary, chart=chart, refs=refs, caveats=caveats, n=len(rows),
                sql={"downtime_events": sql_ev, "production_daily_check": sql_pd})


# ---------------------------------------------------------------------------- downtime trend
def _downtime_trend(db, r, allowed):
    w, p = _where(r)
    sql = ("SELECT date, line_id, SUM(CAST(unplanned_stop_minutes AS INTEGER)), SUM(CAST(planned_stop_minutes AS INTEGER)) "
           f"FROM production_daily WHERE {w} GROUP BY date, line_id ORDER BY date, line_id")
    _, rows = db.execute(sql, tuple(p), allowed)
    lines = sorted({x[1] for x in rows})
    series = [ChartSeries(name=ln, data=[ChartPoint(x=x[0], y=x[2] or 0) for x in rows if x[1] == ln]) for ln in lines]
    metrics, summary = [], {"peak_days": {}}
    for ln in lines:
        vals = [(x[0], x[2] or 0) for x in rows if x[1] == ln]
        tot = sum(v for _, v in vals)
        pk = max(vals, key=lambda t: (t[1], t[0])) if vals else None
        metrics.append(MetricValue(key="unplanned_min", label="Plansız dayanma cəmi", value=tot, unit="dəq", group=ln))
        if pk:
            summary["peak_days"][ln] = {"date": pk[0], "minutes": pk[1]}
            metrics.append(MetricValue(key="peak_day_min", label=f"Ən yüksək gün ({pk[0]})", value=pk[1], unit="dəq", group=ln))
    chart = ChartSpec(chart_id="", type="line", title="Gündəlik plansız dayanma", x_label="Tarix",
                      y_label="Plansız dayanma (dəq)", unit="dəq", series=series)
    return dict(table=DataTable(columns=["date", "line_id", "unplanned_min", "planned_min"],
                                rows=[[x[0], x[1], x[2] or 0, x[3] or 0] for x in rows]),
                metrics=metrics, summary=summary, chart=chart, refs=[], caveats=[], n=len(rows), sql={"production_daily": sql})


# ---------------------------------------------------------------------------- production vs target (plant level)
def _production_vs_target(db, r, allowed):
    sql = ("SELECT date, CAST(target_units AS REAL), CAST(actual_produced_units AS INTEGER), CAST(good_units AS INTEGER) "
           "FROM management_daily WHERE date BETWEEN ? AND ? ORDER BY date")
    _, rows = db.execute(sql, (r.date_from, r.date_to), allowed)
    tgt, act, good = sum(x[1] for x in rows), sum(x[2] for x in rows), sum(x[3] for x in rows)
    att = round(100 * act / tgt, 2) if tgt else None
    below = sum(1 for x in rows if x[2] < x[1])
    metrics = [MetricValue(key="target_units", label="Hədəf (plan)", value=int(tgt), unit="vahid"),
               MetricValue(key="actual_units", label="Faktiki istehsal", value=act, unit="vahid"),
               MetricValue(key="good_units", label="Yaxşı məhsul", value=good, unit="vahid"),
               MetricValue(key="attainment_pct", label="Plan yerinə yetirmə", value=att, unit="%"),
               MetricValue(key="days_below_target", label="Hədəfdən aşağı günlər", value=below, unit="gün")]
    caveats = ["Hədəf (target_units) yalnız zavod səviyyəsindədir; xətt filtri tətbiq edilə bilməz."] if r.lines else []
    chart = ChartSpec(chart_id="", type="line", title="Plan və faktiki istehsal", x_label="Tarix", y_label="Vahid",
                      unit="vahid", series=[ChartSeries(name="Hədəf", data=[ChartPoint(x=x[0], y=x[1]) for x in rows]),
                                            ChartSeries(name="Faktiki", data=[ChartPoint(x=x[0], y=x[2]) for x in rows])])
    return dict(table=DataTable(columns=["date", "target_units", "actual_units", "good_units"],
                                rows=[[x[0], int(x[1]), x[2], x[3]] for x in rows]),
                metrics=metrics, summary={"attainment_pct": att, "days": len(rows), "days_below_target": below},
                chart=chart, refs=[], caveats=caveats, n=len(rows), sql={"management_daily": sql})


# ---------------------------------------------------------------------------- production by line
def _production_by_line(db, r, allowed):
    w, p = _where(r)
    sql = ("SELECT line_id, SUM(CAST(produced_units AS INTEGER)), SUM(CAST(good_units AS INTEGER)), "
           "SUM(CAST(rejected_units AS INTEGER)), AVG(CAST(availability_pct AS REAL)), COUNT(*) "
           f"FROM production_daily WHERE {w} GROUP BY line_id ORDER BY line_id")
    _, rows = db.execute(sql, tuple(p), allowed)
    metrics = []
    for ln, prod, good, rej, av, n in rows:
        metrics += [MetricValue(key="produced_units", label="Faktiki istehsal", value=prod, unit="vahid", group=ln),
                    MetricValue(key="good_units", label="Yaxşı məhsul", value=good, unit="vahid", group=ln),
                    MetricValue(key="yield_pct", label="Yaxşı məhsul payı", value=round(100 * good / prod, 2) if prod else None, unit="%", group=ln),
                    MetricValue(key="avg_availability_pct", label="Orta əlçatanlıq (sadə orta)", value=round(av, 2), unit="%", group=ln)]
    chart = ChartSpec(chart_id="", type="bar", title="Xətlər üzrə faktiki istehsal", x_label="İstehsal xətti",
                      y_label="Vahid", unit="vahid", series=[
                          ChartSeries(name="Faktiki", data=[ChartPoint(x=x[0], y=x[1]) for x in rows]),
                          ChartSeries(name="Yaxşı", data=[ChartPoint(x=x[0], y=x[2]) for x in rows])])
    top = max(rows, key=lambda x: x[1])[0] if rows else None
    return dict(table=DataTable(columns=["line_id", "produced_units", "good_units", "rejected_units", "avg_availability_pct", "days"],
                                rows=[[a, b, c, d, round(e, 2), f] for a, b, c, d, e, f in rows]),
                metrics=metrics, summary={"leader_produced": top}, chart=chart, refs=[],
                caveats=["Əlçatanlıq günlərin sadə orta göstəricisidir (iş vaxtı ilə çəkilməyib)."], n=len(rows),
                sql={"production_daily": sql})


# ---------------------------------------------------------------------------- quality
def _quality_by_line(db, r, allowed):
    w, p = _where(r)
    sql = ("SELECT line_id, COUNT(*), SUM(CAST(sampled_units AS INTEGER)), SUM(CAST(sample_rejects AS INTEGER)), "
           "SUM(CASE WHEN disposition='HOLD' THEN 1 ELSE 0 END), SUM(CAST(hold_units AS INTEGER)), "
           f"GROUP_CONCAT(CASE WHEN disposition='HOLD' THEN qc_id END) FROM quality_samples WHERE {w} "
           "GROUP BY line_id ORDER BY line_id")
    _, rows = db.execute(sql, tuple(p), allowed)
    metrics, table = [], []
    for ln, n, samp, rej, holds, hold_u, hold_ids in rows:
        pct = round(100 * rej / samp, 2) if samp else None
        table.append([ln, n, samp, rej, pct, holds, hold_u])
        metrics += [MetricValue(key="reject_pct", label="Nümunə qüsur faizi", value=pct, unit="%", group=ln),
                    MetricValue(key="hold_samples", label="HOLD qərarlı nümunə", value=holds, unit="nümunə", group=ln),
                    MetricValue(key="hold_units", label="HOLD vahidləri", value=hold_u or 0, unit="vahid", group=ln)]
    refs = [x for row in rows for x in (row[6] or "").split(",") if x]
    chart = ChartSpec(chart_id="", type="bar", title="Xətlər üzrə nümunə qüsur faizi", x_label="İstehsal xətti",
                      y_label="Qüsur faizi (%)", unit="%", series=[ChartSeries(name="Qüsur %", data=[ChartPoint(x=t[0], y=t[4]) for t in table])])
    return dict(table=DataTable(columns=["line_id", "samples", "sampled_units", "sample_rejects", "reject_pct", "hold_samples", "hold_units"], rows=table),
                metrics=metrics, summary={"total_hold_units": sum(t[6] or 0 for t in table), "total_hold_samples": sum(t[5] for t in table)},
                chart=chart, refs=refs, caveats=["Qüsur faizi nümunələr üzrədir (qüsurlu nümunə / yoxlanan nümunə), bütün istehsalın qüsur faizi deyil."],
                n=len(rows), sql={"quality_samples": sql})


def _quality_trend(db, r, allowed):
    w, p = _where(r)
    sql = ("SELECT date, SUM(CAST(sampled_units AS INTEGER)), SUM(CAST(sample_rejects AS INTEGER)), "
           f"SUM(CAST(hold_units AS INTEGER)) FROM quality_samples WHERE {w} GROUP BY date ORDER BY date")
    _, rows = db.execute(sql, tuple(p), allowed)
    pts = [(d, round(100 * rj / s, 2) if s else None, h or 0, rj, s) for d, s, rj, h in rows]
    tot_s, tot_r = sum(x[4] for x in pts), sum(x[3] for x in pts)
    worst = max(pts, key=lambda t: (t[1] or 0, t[0])) if pts else None
    metrics = [MetricValue(key="reject_pct_period", label="Dövr üzrə nümunə qüsur faizi", value=round(100 * tot_r / tot_s, 2) if tot_s else None, unit="%"),
               MetricValue(key="hold_units_period", label="HOLD vahidləri (cəmi)", value=sum(x[2] for x in pts), unit="vahid")]
    if worst:
        metrics.append(MetricValue(key="worst_day_reject_pct", label=f"Ən yüksək qüsur günü ({worst[0]})", value=worst[1], unit="%"))
    chart = ChartSpec(chart_id="", type="line", title="Gündəlik nümunə qüsur faizi", x_label="Tarix", y_label="Qüsur faizi (%)",
                      unit="%", series=[ChartSeries(name="Qüsur %", data=[ChartPoint(x=t[0], y=t[1]) for t in pts])])
    return dict(table=DataTable(columns=["date", "reject_pct", "hold_units", "sample_rejects", "sampled_units"], rows=[list(t) for t in pts]),
                metrics=metrics, summary={"worst_day": {"date": worst[0], "reject_pct": worst[1]} if worst else None},
                chart=chart, refs=[], caveats=["Hər gün bütün seçilmiş xətlərin nümunələri birləşdirilib."], n=len(rows),
                sql={"quality_samples": sql})


# ---------------------------------------------------------------------------- downtime causes (maintenance columns)
def _downtime_group(col: str, label: str):
    def run(db, r, allowed):
        w, p = _where(r)
        sql = (f"SELECT {col}, COUNT(*), SUM(CAST(duration_min AS INTEGER)), "
               "SUM(CASE WHEN stop_class='unplanned' THEN CAST(duration_min AS INTEGER) ELSE 0 END), GROUP_CONCAT(downtime_id) "
               f"FROM downtime_events WHERE {w} GROUP BY {col} ORDER BY SUM(CAST(duration_min AS INTEGER)) DESC, {col}")
        _, rows = db.execute(sql, tuple(p), allowed)
        metrics = [MetricValue(key="total_min", label=f"{label}: cəmi dayanma", value=x[2], unit="dəq", group=str(x[0])) for x in rows]
        chart = ChartSpec(chart_id="", type="bar", title=f"{label} üzrə dayanma", x_label=label, y_label="Dayanma (dəq)", unit="dəq",
                          series=[ChartSeries(name="Cəmi dəq", data=[ChartPoint(x=str(x[0]), y=x[2]) for x in rows]),
                                  ChartSeries(name="Hadisə sayı", data=[ChartPoint(x=str(x[0]), y=x[1]) for x in rows])])
        return dict(table=DataTable(columns=[col, "events", "total_min", "unplanned_min"], rows=[[x[0], x[1], x[2], x[3]] for x in rows]),
                    metrics=metrics, summary={"top": [{col: x[0], "events": x[1], "minutes": x[2]} for x in rows[:5]],
                                              "most_events": max(rows, key=lambda x: (x[1], x[2]))[0] if rows else None},
                    chart=chart, refs=[i for x in rows for i in (x[4] or "").split(",") if i],
                    caveats=["'Ən çox' həm dayanma müddəti, həm hadisə sayı ilə ölçülə bilər; cədvəldə hər ikisi göstərilib."],
                    n=len(rows), sql={"downtime_events": sql})
    return run



# ---------------------------------------------------------------------------- sales fulfilment (sales_dispatch)
def _sales_fulfillment(db, r, allowed):
    sql = ("SELECT date, COUNT(*), SUM(CAST(ordered_units AS INTEGER)), SUM(CAST(shipped_units AS INTEGER)), "
           "SUM(CAST(backlog_units AS INTEGER)), SUM(CASE WHEN CAST(backlog_units AS INTEGER) > 0 THEN 1 ELSE 0 END), "
           "GROUP_CONCAT(CASE WHEN CAST(backlog_units AS INTEGER) > 0 THEN order_id END) "
           "FROM sales_dispatch WHERE date BETWEEN ? AND ? GROUP BY date ORDER BY date")
    _, rows = db.execute(sql, (r.date_from, r.date_to), allowed)
    orders, ordered, shipped = sum(x[1] for x in rows), sum(x[2] for x in rows), sum(x[3] for x in rows)
    backlog, partial = sum(x[4] for x in rows), sum(x[5] for x in rows)
    rate = round(100 * shipped / ordered, 2) if ordered else None
    metrics = [MetricValue(key="orders", label="Sifariş sayı", value=orders, unit="sifariş"),
               MetricValue(key="ordered_units", label="Sifariş edilən", value=ordered, unit="vahid"),
               MetricValue(key="shipped_units", label="Göndərilən", value=shipped, unit="vahid"),
               MetricValue(key="backlog_units", label="Göndərilməyən qalıq", value=backlog, unit="vahid"),
               MetricValue(key="fulfillment_pct", label="Yerinə yetirmə faizi", value=rate, unit="%"),
               MetricValue(key="partial_orders", label="Qismən göndərilən sifariş", value=partial, unit="sifariş")]
    chart = ChartSpec(chart_id="", type="bar", title="Gündəlik göndərilməyən qalıq", x_label="Tarix", y_label="Qalıq (vahid)", unit="vahid",
                      series=[ChartSeries(name="Qalıq", data=[ChartPoint(x=x[0], y=x[4]) for x in rows])])
    caveats = ["Qalıq göndərilməmiş vahidlərdir (sifariş − göndəriş); gecikmənin səbəbi bu hesablamadan çıxarılmır."]
    if not backlog and rows:
        caveats.append("Seçilmiş dövrdə qeydə alınmış qalıq 0-dır (məlumat var, qalıq yoxdur).")
    return dict(table=DataTable(columns=["date", "orders", "ordered_units", "shipped_units", "backlog_units", "partial_orders"],
                                rows=[[x[0], x[1], x[2], x[3], x[4], x[5]] for x in rows]),
                metrics=metrics, summary={"fulfillment_pct": rate, "backlog_units": backlog, "partial_orders": partial, "orders": orders,
                                          "days_with_backlog": sum(1 for x in rows if x[4] > 0)},
                chart=chart, refs=[i for x in rows for i in (x[6] or "").split(",") if i], caveats=caveats, n=len(rows), sql={"sales_dispatch": sql})


# ---------------------------------------------------------------------------- maintenance frequency (work orders, NOT downtime minutes)
def _maintenance_frequency(db, r, allowed):
    w, p = _where(r)
    sql = ("SELECT line_id, work_type, COUNT(*), SUM(CASE WHEN downtime_id <> '' THEN 1 ELSE 0 END), GROUP_CONCAT(wo_id) "
           f"FROM maintenance_work_orders WHERE {w} GROUP BY line_id, work_type ORDER BY line_id, work_type")
    _, rows = db.execute(sql, tuple(p), allowed)
    lines = sorted({x[0] for x in rows})
    types = sorted({x[1] for x in rows})
    cnt = {(x[0], x[1]): x[2] for x in rows}
    metrics = [MetricValue(key="work_orders", label="İş əmri sayı", value=sum(v for (l, _t), v in cnt.items() if l == ln), unit="iş əmri", group=ln) for ln in lines]
    metrics += [MetricValue(key="corrective", label="Düzəldici (corrective)", value=cnt.get((ln, "corrective"), 0), unit="iş əmri", group=ln) for ln in lines]
    chart = ChartSpec(chart_id="", type="bar", title="Xətlər üzrə iş əmrləri (növə görə)", x_label="İstehsal xətti", y_label="İş əmri sayı", unit="iş əmri",
                      series=[ChartSeries(name=t, data=[ChartPoint(x=ln, y=cnt.get((ln, t), 0)) for ln in lines]) for t in types])
    return dict(table=DataTable(columns=["line_id", "work_type", "work_orders", "linked_to_downtime"], rows=[[x[0], x[1], x[2], x[3]] for x in rows]),
                metrics=metrics, summary={"corrective_by_line": {ln: cnt.get((ln, "corrective"), 0) for ln in lines},
                                          "total": sum(cnt.values())},
                chart=chart, refs=[i for x in rows for i in (x[4] or "").split(",") if i],
                caveats=["Bu, iş əmrlərinin SAYIDIR; dayanma dəqiqələri deyil. Nasazlıq sayı ilə nasazlıqla bağlı dayanma müddəti fərqli göstəricilərdir."],
                n=len(rows), sql={"maintenance_work_orders": sql})


# ---------------------------------------------------------------------------- finished-goods availability (inventory snapshots)
def _inventory_availability(db, r, allowed):
    sql = ("SELECT item_code, COUNT(*), MIN(CAST(balance_after AS INTEGER)), AVG(CAST(balance_after AS REAL)), SUM(CAST(qty_hold AS INTEGER)) "
           "FROM inventory_movements WHERE date BETWEEN ? AND ? AND movement_type = 'daily_available_snapshot' GROUP BY item_code ORDER BY item_code")
    _, rows = db.execute(sql, (r.date_from, r.date_to), allowed)
    metrics = []
    for code, n, mn, av, hold in rows:
        metrics += [MetricValue(key="avg_available", label="Orta sərbəst qalıq", value=round(av, 1), unit="vahid", group=code),
                    MetricValue(key="min_available", label="Ən aşağı sərbəst qalıq", value=mn, unit="vahid", group=code),
                    MetricValue(key="hold_units", label="HOLD vahidləri (cəmi)", value=hold or 0, unit="vahid", group=code)]
    chart = ChartSpec(chart_id="", type="bar", title="SKU üzrə orta sərbəst qalıq", x_label="SKU", y_label="Vahid", unit="vahid",
                      series=[ChartSeries(name="Orta qalıq", data=[ChartPoint(x=x[0], y=round(x[3], 1)) for x in rows]),
                              ChartSeries(name="Ən aşağı qalıq", data=[ChartPoint(x=x[0], y=x[2]) for x in rows])])
    return dict(table=DataTable(columns=["item_code", "days", "min_available", "avg_available", "hold_units"], rows=[[x[0], x[1], x[2], round(x[3], 1), x[4] or 0] for x in rows]),
                metrics=metrics, summary={"lowest_min": min(rows, key=lambda x: x[2])[0] if rows else None}, chart=chart, refs=[],
                caveats=["Yalnız hazır məhsulun gündəlik 'sərbəst qalıq' görüntüləri (daily_available_snapshot) hesablanır; ehtiyat hissələri daxil deyil."],
                n=len(rows), sql={"inventory_movements": sql})


_DT_BASE = _cols("downtime_events", "downtime_id", "date", "line_id", "duration_min", "stop_class")
METRICS: dict[str, Metric] = {m.id: m for m in [
    Metric("downtime_by_line", "Xətlər üzrə dayanma müddəti",
           "Plansız və planlı dayanma dəqiqələri downtime_events cədvəlindən xətt üzrə cəmlənir (stop_class); "
           "reytinq plansız dayanmaya görədir; gündəlik istehsal cədvəli ilə uzlaşdırılır.",
           _DT_BASE | _cols("production_daily", "line_id", "date", "unplanned_stop_minutes", "planned_stop_minutes"), _downtime_by_line),
    Metric("downtime_trend_daily", "Gündəlik dayanma dinamikası",
           "production_daily cədvəlindən gün və xətt üzrə plansız/planlı dayanma dəqiqələri.",
           _cols("production_daily", "line_id", "date", "unplanned_stop_minutes", "planned_stop_minutes"), _downtime_trend),
    Metric("production_vs_target", "Plan və faktiki istehsal (zavod səviyyəsi)",
           "management_daily: target_units ilə actual_produced_units gün üzrə müqayisə olunur; yerinə yetirmə = faktiki/hədəf.",
           _cols("management_daily", "date", "target_units", "actual_produced_units", "good_units"), _production_vs_target),
    Metric("production_by_line", "Xətlər üzrə istehsal",
           "production_daily: produced_units, good_units, rejected_units cəmi və orta availability_pct.",
           _cols("production_daily", "line_id", "date", "produced_units", "good_units", "rejected_units", "availability_pct"), _production_by_line),
    Metric("quality_by_line", "Xətlər üzrə keyfiyyət (nümunə qüsuru və HOLD)",
           "quality_samples: qüsurlu nümunə / yoxlanan nümunə, HOLD qərarlı nümunələr və HOLD vahidləri.",
           _cols("quality_samples", "qc_id", "date", "line_id", "sampled_units", "sample_rejects", "disposition", "hold_units"), _quality_by_line),
    Metric("quality_trend_daily", "Keyfiyyət dinamikası",
           "quality_samples: gün üzrə nümunə qüsur faizi və HOLD vahidləri.",
           _cols("quality_samples", "date", "line_id", "sampled_units", "sample_rejects", "hold_units"), _quality_trend),
    Metric("downtime_by_failure_class", "Nasazlıq növü üzrə dayanma",
           "downtime_events: failure_class üzrə hadisə sayı və dayanma dəqiqələri (maintenance məlumatı).",
           _DT_BASE | _cols("downtime_events", "failure_class"), _downtime_group("failure_class", "Nasazlıq növü")),
    Metric("sales_fulfillment", "Satış və göndəriş icrası",
           "sales_dispatch: sifariş edilən, göndərilən və qalıq vahidlər; yerinə yetirmə = göndərilən / sifariş edilən.",
           _cols("sales_dispatch", "order_id", "date", "ordered_units", "shipped_units", "backlog_units"), _sales_fulfillment),
    Metric("maintenance_frequency", "Texniki xidmət iş əmrlərinin tezliyi",
           "maintenance_work_orders: xətt və iş növü üzrə iş əmri sayı (dayanma dəqiqələri deyil).",
           _cols("maintenance_work_orders", "wo_id", "date", "line_id", "work_type", "downtime_id"), _maintenance_frequency),
    Metric("inventory_availability", "Hazır məhsulun anbar mövcudluğu",
           "inventory_movements (daily_available_snapshot): SKU üzrə orta/minimum sərbəst qalıq və HOLD vahidləri.",
           _cols("inventory_movements", "item_code", "date", "movement_type", "qty_hold", "balance_after"), _inventory_availability),
    Metric("downtime_by_equipment", "Avadanlıq üzrə dayanma",
           "downtime_events: equipment_id üzrə hadisə sayı və dayanma dəqiqələri (maintenance məlumatı).",
           _DT_BASE | _cols("downtime_events", "equipment_id"), _downtime_group("equipment_id", "Avadanlıq")),
]}


def run_metric(db: AnalyticsDB, role: str, req: MetricRequest) -> AnalyticsResult:
    validate_request(req)
    m = METRICS[req.metric]
    missing = policy.missing_access(role, m.columns)
    if missing:
        raise AnalyticsAccessDenied(missing)
    out = m.run(db, req, m.columns)
    calc_id = stable_id("calc", req.metric, req.date_from, req.date_to, ",".join(req.lines))
    chart = out["chart"]
    if chart:
        chart.chart_id = calc_id.replace("calc_", "chart_")
    refs = out["refs"]
    tables = sorted({t for t, _ in m.columns})
    no_data = out["n"] == 0
    caveats = list(out["caveats"])
    if no_data:
        caveats.append("Seçilmiş dövr və filtrlər üçün məlumat tapılmadı.")
    return AnalyticsResult(
        calc_id=calc_id, metric=m.id, title=m.title, definition=m.definition,
        period=Period(date_from=req.date_from, date_to=req.date_to, defaulted=req.period_defaulted, label=req.period_label),
        filters={"lines": req.lines}, metrics=out["metrics"], summary=out["summary"], table=out["table"], chart=chart,
        source={"database": DB_NAME, "tables": tables, "columns": sorted(f"{t}.{c}" for t, c in m.columns),
                "synthetic_demo_data": True},
        sql={"templates": out["sql"], "parameters": {"date_from": req.date_from, "date_to": req.date_to, "lines": req.lines},
             "read_only": True},
        row_count=out["n"], record_refs=refs[:MAX_REFS], record_refs_truncated=len(refs) > MAX_REFS,
        caveats=caveats, assumptions=list(req.assumptions), no_data=no_data)
