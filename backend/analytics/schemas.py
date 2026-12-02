"""Typed, frontend-ready analytics results. Everything here is COMPUTED by SQL, never written by an LLM."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class Period(BaseModel):
    date_from: str
    date_to: str
    defaulted: bool = False          # True when the user gave no period and the full data range was used
    label: str = ""


class MetricValue(BaseModel):
    key: str
    label: str
    value: float | int | str | None
    unit: str | None = None
    group: str | None = None         # e.g. the line this value belongs to


class ChartPoint(BaseModel):
    x: str | float
    y: float | int | None


class ChartSeries(BaseModel):
    name: str
    data: list[ChartPoint]


class ChartSpec(BaseModel):
    chart_id: str
    type: Literal["bar", "line"]
    title: str
    x_label: str
    y_label: str
    unit: str | None = None
    stacked: bool = False
    series: list[ChartSeries]


class DataTable(BaseModel):
    columns: list[str]
    rows: list[list[Any]]


class AnalyticsResult(BaseModel):
    calc_id: str
    kind: Literal["sql_aggregation"] = "sql_aggregation"
    metric: str
    title: str
    definition: str
    period: Period
    filters: dict[str, Any] = Field(default_factory=dict)
    metrics: list[MetricValue] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)       # leaders, totals (computed facts)
    table: DataTable
    chart: ChartSpec | None = None
    source: dict[str, Any]                                      # database, tables, columns
    sql: dict[str, Any]                                         # template statement + bound parameters (disclosure)
    row_count: int = 0
    record_refs: list[str] = Field(default_factory=list)        # source record ids that were aggregated (may be truncated)
    record_refs_truncated: bool = False
    evidence_links: list[str] = Field(default_factory=list)     # evidence ids of those records; context, NOT proof of the aggregate
    caveats: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    no_data: bool = False
