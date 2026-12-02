/** Types mirror the REAL backend schemas (backend/agent/schemas.py, backend/analytics/schemas.py). */
export type Rect = [number, number, number, number]; // PyMuPDF page coordinates, points, top-left origin

export interface Warning_ { code: string; message: string }

export interface Citation {
  citation_id: number;
  evidence_id: string;
  source_file: string;
  page_number: number; // 1-based
  record_id: string | null;
  department: string;
  date: string;
  evidence_text: string; // verbatim from the evidence index
  highlight_rects: Rect[];
  resolved_highlight_rects: Rect[];
  anchor_status: string; // original | narrowed | relocated | conflict_unresolved
  provenance: "verbatim_text";
  pdf_url: string;
  reliability: string | null;
}

export interface CalcRef { ref_id: string; calc_id: string; kind: "sql_aggregation"; title: string; metric: string }

export interface AnswerBlock {
  block_id: number; group: number; kind: "heading" | "paragraph" | "bullet" | "note";
  text: string; citation_ids: number[]; calc_refs: string[]; verified: boolean; flags: string[];
}

export interface IncidentItem { text: string; time: string | null; status: string | null; citation_ids: number[] }
export interface IncidentAnalysis {
  title: string | null; summary: string | null; confirmed_cause: IncidentItem | null;
  first_symptoms: IncidentItem[]; timeline: IncidentItem[];
  downtime: { duration_minutes: number | null; start: string | null; end: string | null; citation_ids: number[] } | null;
  repair_actions: IncidentItem[]; operational_impact: IncidentItem[]; unverified_observations: IncidentItem[];
  evidence_gaps: string[];
}

export interface MetricValue { key: string; label: string; value: number | string | null; unit: string | null; group: string | null }
export interface ChartPoint { x: string | number; y: number | null }
export interface ChartSeries { name: string; data: ChartPoint[] }
export interface ChartSpec {
  chart_id: string; type: "bar" | "line"; title: string; x_label: string; y_label: string; unit: string | null;
  stacked: boolean; series: ChartSeries[];
}
export interface AnalyticsResult {
  calc_id: string; kind: "sql_aggregation"; metric: string; title: string; definition: string;
  period: { date_from: string; date_to: string; defaulted: boolean; label: string };
  filters: Record<string, unknown>; metrics: MetricValue[]; summary: Record<string, unknown>;
  table: { columns: string[]; rows: (string | number | null)[][] };
  chart: ChartSpec | null;
  source: { database: string; tables: string[]; columns: string[]; synthetic_demo_data?: boolean };
  sql: { templates: Record<string, string>; parameters: Record<string, unknown>; read_only: boolean };
  row_count: number; record_refs: string[]; record_refs_truncated: boolean; evidence_links: string[];
  caveats: string[]; assumptions: string[]; no_data: boolean;
}

export interface ReportSection {
  section_id: string; title: string;
  kind: "executive_summary" | "key_metrics" | "charts" | "incident_analysis" | "findings" | "recommendations" | "sources";
  narrative: string | null; narrative_status: "pending_stage6" | "computed" | "unavailable";
  facts: string[]; calc_ids: string[]; chart_ids: string[]; evidence_ids: string[];
  incidents: Record<string, unknown>[]; is_recommendation: boolean; note: string | null;
}
export interface ReportContext {
  report_id: string; title: string; scope: Record<string, unknown>;
  period: { date_from: string; date_to: string; defaulted: boolean; label: string; assumptions: string[] };
  sections: ReportSection[]; metrics: MetricValue[]; charts: ChartSpec[]; analytics: AnalyticsResult[];
  citations: Citation[]; source_list: Record<string, unknown>[]; skipped: { metric: string; reason: string }[];
  generation_metadata: Record<string, unknown>; status: "context_ready"; pdf_status: string;
}

export type Intent = "document_qa" | "analytics" | "combined" | "report" | "invalid" | "unsupported";
export interface AskResponse {
  request_id: string; question: string; intent: Intent; answer: string | null;
  answer_blocks: AnswerBlock[];
  answer_format: "conversational" | "incident_analysis" | "analytics_summary" | "report_plan" | "none";
  incident_analysis: IncidentAnalysis | null;
  claims: { text: string; status: string; citation_ids: number[]; calc_refs: string[] }[];
  citations: Citation[]; calculations: CalcRef[]; metrics: MetricValue[]; charts: ChartSpec[];
  analytics: AnalyticsResult[]; report_context: ReportContext | null; candidate_sources: Citation[];
  conversation_id: string | null; assistant_message_id: string | null; user_message_id: string | null; report_job: ReportJob | null;
  conversation_context: { followup: boolean; used: string | null; entities?: Record<string, unknown> } | null;
  clarification: { message?: string; question?: string; suggested_events?: { downtime_id: string; date: string; line_id: string; duration_min: number }[]; basis?: string } | null;
  warnings: Warning_[]; execution_metadata: Record<string, unknown>; dataset_notice: string;
}

export interface User { id: number | null; username: string; display_name: string; role: string }

export interface ReportBlock extends AnswerBlock {}
export interface ReportKpi { label: string; value: number | string | null; unit: string | null; group: string | null; calc_ref: string }
export interface ReportSectionDoc { section_id: string; title: string; kind: "analysis" | "incidents" | "findings" | "limitations" | "recommendations"; blocks: AnswerBlock[]; chart_refs: string[]; table_refs: string[] }
export interface ReportCalc {
  ref_id: string; calc_id: string; metric: string; title: string; definition: string; period: { date_from: string; date_to: string; defaulted: boolean; label: string };
  filters: Record<string, unknown>; source: { database: string; tables: string[]; columns: string[] }; sql_templates: Record<string, string>; sql_parameters: Record<string, unknown>;
  caveats: string[]; assumptions: string[]; row_count: number; record_refs: string[];
}
export interface ReportDocument {
  report_id: string; title: string; subtitle: string; request: string; language: string; created_at: number;
  scope: { kind: string; period: { date_from: string; date_to: string; defaulted: boolean; label: string }; lines: string[] | string; coverage: string; detail: string; assumptions: string[] };
  executive_summary: AnswerBlock[]; kpis: ReportKpi[]; sections: ReportSectionDoc[];
  charts: { calc_ref: string; chart: ChartSpec; caption: string }[];
  tables: { calc_ref: string; title: string; columns: string[]; rows: (string | number | null)[][]; note: string | null }[];
  calculations: ReportCalc[]; citations: Citation[]; limitations: string[];
  generation: { narrative_available: boolean; llm: { provider: string; model: string } | null; llm_error: string | null; timings_ms?: Record<string, number>; investigated_incidents: string[]; removed_uncited_or_unsupported_blocks: number };
  dataset_notice: string;
}
export type ReportStatus = "queued" | "collecting" | "narrating" | "rendering" | "completed" | "failed";
export interface ReportRow { id: string; title: string; status: ReportStatus; stage: string; error: string | null; request: string; conversationId: string | null; createdAt: number; finishedAt: number | null; pdfAvailable: boolean; timings: Record<string, number> | null; content?: ReportDocument | null }
export interface ReportJob { id: string; status: ReportStatus; title: string; duplicate: boolean; scope: Record<string, unknown> }
export interface SourceDoc { file: string; title: string; department: string; pages: number; date_from: string; date_to: string; chunks: number; type: string }
export interface AdminUser { id: number; username: string; email: string | null; display_name: string; role: string; active: boolean }
export interface AccessInfo { roles: string[]; departments: Record<string, string[]>; tables: Record<string, { department: string; roles: string[] }>; documents: { file: string; title: string; department: string; roles: string[] }[] }

export interface Health {
  status: string; app_name: string; tagline: string; dataset_notice: string;
  llm: { provider?: string; model?: string; configured: boolean; reason?: string } | null;
  analytics_db: boolean | null; retrieval: { chunks: number; roles: string[]; embedding_model: string } | null;
  auth: string; reference_date?: string; timezone?: string;
}
export interface Branding { app_name: string; tagline: string; description: string }

export type Role = "admin" | "manager" | "production" | "maintenance" | "quality" | "warehouse" | "sales" | "hse";

export interface Message {
  id: string; kind: "user" | "assistant"; text: string; createdAt: number;
  response?: AskResponse; error?: { code: string; message: string }; elapsedMs?: number; question?: string;
}
export interface Conversation { id: string; title: string; createdAt: number; updatedAt: number; messages: Message[]; messageCount?: number }
