"""API/response schemas shared by the orchestrator and FastAPI layer."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.analytics.schemas import AnalyticsResult, ChartSpec, MetricValue

DATASET_NOTICE = "Bu, sintetik demo məlumatdır; real müəssisə sənədi deyil."


class AskRequest(BaseModel):
    question: str = Field(..., max_length=1500)
    role: str | None = Field(default=None, description="IGNORED in normal mode; honoured only when the test-only demo header mode is enabled")
    conversation_id: str | None = None
    debug: bool = False


class Warning_(BaseModel):
    code: str
    message: str


class Citation(BaseModel):
    citation_id: int                       # the [n] shown in the answer text
    evidence_id: str
    source_file: str
    page_number: int
    record_id: str | None
    department: str
    date: str
    evidence_text: str                     # verbatim, copied from the evidence index (never LLM output)
    highlight_rects: list[list[float]]     # original coordinates
    resolved_highlight_rects: list[list[float]]   # coordinates the viewer should use
    anchor_status: str
    provenance: Literal["verbatim_text"] = "verbatim_text"
    pdf_url: str
    reliability: str | None = None         # e.g. confirmed_technical_record / operator_observation_preliminary


class CalcRef(BaseModel):
    ref_id: str                            # the [H1] shown in the answer text
    calc_id: str
    kind: Literal["sql_aggregation"] = "sql_aggregation"
    title: str
    metric: str


class IncidentItem(BaseModel):
    text: str
    time: str | None = None
    status: str | None = None
    citation_ids: list[int] = Field(default_factory=list)


class IncidentAnalysis(BaseModel):
    title: str | None = None
    summary: str | None = None
    confirmed_cause: IncidentItem | None = None
    first_symptoms: list[IncidentItem] = Field(default_factory=list)
    timeline: list[IncidentItem] = Field(default_factory=list)
    downtime: dict[str, Any] | None = None
    repair_actions: list[IncidentItem] = Field(default_factory=list)
    operational_impact: list[IncidentItem] = Field(default_factory=list)
    unverified_observations: list[IncidentItem] = Field(default_factory=list)
    evidence_gaps: list[str] = Field(default_factory=list)


class AnswerBlock(BaseModel):
    """One claim/sentence of the answer with its validated sources. The frontend renders markers from these ids only."""
    block_id: int
    group: int                              # blocks with the same group form one paragraph / list
    kind: Literal["heading", "paragraph", "bullet", "note"]
    text: str                               # plain text (light **bold** allowed), never contains citation markers
    citation_ids: list[int] = Field(default_factory=list)   # -> Citation.citation_id
    calc_refs: list[str] = Field(default_factory=list)      # -> CalcRef.ref_id (H1, H2 …)
    verified: bool = True                   # False: uncited or weakly supported claim (shown as such)
    flags: list[str] = Field(default_factory=list)          # uncited | weak_support | citation_added | note


class Claim(BaseModel):
    text: str
    status: str
    citation_ids: list[int] = Field(default_factory=list)
    calc_refs: list[str] = Field(default_factory=list)


class ReportSection(BaseModel):
    section_id: str
    title: str
    kind: Literal["executive_summary", "key_metrics", "charts", "incident_analysis", "findings", "recommendations", "sources"]
    narrative: str | None = None
    narrative_status: Literal["pending_stage6", "computed", "unavailable"] = "pending_stage6"
    facts: list[str] = Field(default_factory=list)          # deterministic, computed statements
    calc_ids: list[str] = Field(default_factory=list)
    chart_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    incidents: list[dict[str, Any]] = Field(default_factory=list)
    is_recommendation: bool = False                         # recommendations are never established facts
    note: str | None = None


class ReportContext(BaseModel):
    report_id: str
    title: str
    scope: dict[str, Any]
    period: dict[str, Any]
    sections: list[ReportSection]
    metrics: list[MetricValue] = Field(default_factory=list)
    charts: list[ChartSpec] = Field(default_factory=list)
    analytics: list[AnalyticsResult] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    source_list: list[dict[str, Any]] = Field(default_factory=list)
    skipped: list[dict[str, str]] = Field(default_factory=list)
    generation_metadata: dict[str, Any] = Field(default_factory=dict)
    status: Literal["context_ready"] = "context_ready"
    pdf_status: str = "not_implemented (Stage 6)"


class AskResponse(BaseModel):
    request_id: str
    question: str
    intent: Literal["document_qa", "analytics", "combined", "report", "invalid", "unsupported"]
    answer: str | None = None
    answer_blocks: list[AnswerBlock] = Field(default_factory=list)
    answer_format: Literal["conversational", "incident_analysis", "analytics_summary", "report_plan", "none"] = "none"
    incident_analysis: IncidentAnalysis | None = None
    claims: list[Claim] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    calculations: list[CalcRef] = Field(default_factory=list)
    metrics: list[MetricValue] = Field(default_factory=list)
    charts: list[ChartSpec] = Field(default_factory=list)
    analytics: list[AnalyticsResult] = Field(default_factory=list)
    report_context: ReportContext | None = None
    candidate_sources: list[Citation] = Field(default_factory=list)   # retrieved evidence when no answer could be generated
    clarification: dict[str, Any] | None = None
    warnings: list[Warning_] = Field(default_factory=list)
    execution_metadata: dict[str, Any] = Field(default_factory=dict)
    dataset_notice: str = DATASET_NOTICE
    conversation_id: str | None = None
    assistant_message_id: str | None = None
    user_message_id: str | None = None
    report_job: dict[str, Any] | None = None
    conversation_context: dict[str, Any] | None = None
