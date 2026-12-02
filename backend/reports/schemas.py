"""The ONE report representation. The web preview and the PDF renderer both consume exactly this object."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.agent.schemas import AnswerBlock, Citation
from backend.analytics.schemas import ChartSpec, MetricValue


class Kpi(BaseModel):
    label: str
    value: float | int | str | None
    unit: str | None = None
    group: str | None = None
    calc_ref: str                      # "H1"


class ReportTable(BaseModel):
    calc_ref: str
    title: str
    columns: list[str]
    rows: list[list[Any]]
    note: str | None = None


class ReportChart(BaseModel):
    calc_ref: str
    chart: ChartSpec
    caption: str                       # period + filters + calculation reference


class ReportCalc(BaseModel):
    ref_id: str                        # "H1"
    calc_id: str
    metric: str
    title: str
    definition: str
    period: dict[str, Any]
    filters: dict[str, Any]
    source: dict[str, Any]
    sql_templates: dict[str, str]
    sql_parameters: dict[str, Any]
    caveats: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    row_count: int = 0
    record_refs: list[str] = Field(default_factory=list)


class ReportSection(BaseModel):
    section_id: str
    title: str
    kind: Literal["analysis", "incidents", "findings", "limitations", "recommendations"]
    blocks: list[AnswerBlock] = Field(default_factory=list)
    chart_refs: list[str] = Field(default_factory=list)      # calc refs whose chart belongs here
    table_refs: list[str] = Field(default_factory=list)


class ReportDocument(BaseModel):
    report_id: str
    title: str
    subtitle: str
    request: str
    language: str = "az"
    created_at: float
    scope: dict[str, Any]
    executive_summary: list[AnswerBlock] = Field(default_factory=list)
    kpis: list[Kpi] = Field(default_factory=list)
    sections: list[ReportSection] = Field(default_factory=list)
    charts: list[ReportChart] = Field(default_factory=list)
    tables: list[ReportTable] = Field(default_factory=list)
    calculations: list[ReportCalc] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)        # deterministic disclosures (never LLM-written)
    generation: dict[str, Any] = Field(default_factory=dict)
    dataset_notice: str = "Bu, sintetik demo məlumatdır; real müəssisə sənədi deyil."


class IncidentRef(BaseModel):
    downtime_id: str
    date: str
    line_id: str
    duration_min: int
    stop_class: str
    evidence_ids: list[str] = Field(default_factory=list)


__all__ = ["Kpi", "ReportTable", "ReportChart", "ReportCalc", "ReportSection", "ReportDocument", "IncidentRef", "MetricValue"]
