import { CheckCircle2, Clock, Gauge, Wrench, Eye, HelpCircle, AlertTriangle, TrendingDown } from "lucide-react";
import type { IncidentAnalysis, IncidentItem } from "../lib/types";
import { Badge, Card } from "./common";
import { Cites } from "./Cites";

const Mk = ({ ids }: { ids: number[] }) => <Cites ids={ids} />;

function Metric({ icon: Icon, label, value, ids }: { icon: typeof Clock; label: string; value: string; ids?: number[] }) {
  return (
    <div className="rounded-lg border border-line bg-white p-3">
      <p className="flex items-center gap-1.5 text-xs text-muted"><Icon className="h-3.5 w-3.5" /> {label}</p>
      <p className="mt-1 text-lg font-semibold leading-tight">{value}{ids ? <Mk ids={ids} /> : null}</p>
    </div>
  );
}

function List({ title, icon: Icon, items, badge }: { title: string; icon: typeof Wrench; items: IncidentItem[]; badge?: string }) {
  if (!items.length) return null;
  return (
    <div>
      <h5 className="mb-2 flex items-center gap-2 text-sm font-semibold"><Icon className="h-4 w-4 text-muted" />{title}{badge && <Badge tone="amber">{badge}</Badge>}</h5>
      <ul className="space-y-1.5 text-sm">
        {items.map((it, i) => (
          <li key={i} className="flex gap-2"><span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-slate-400" />
            <span>{it.time && <b className="mr-1 tabular-nums">{it.time}</b>}{it.text}<Mk ids={it.citation_ids} /></span></li>
        ))}
      </ul>
    </div>
  );
}

/** Dedicated investigation view. Only fields the backend actually returned are rendered; empty ones are omitted, never filled. */
export default function IncidentCard({ ia }: { ia: IncidentAnalysis }) {
  const cc = ia.confirmed_cause, dt = ia.downtime;
  const hasAny = cc || dt || ia.timeline.length || ia.first_symptoms.length || ia.repair_actions.length || ia.operational_impact.length || ia.unverified_observations.length || ia.evidence_gaps.length || ia.summary;
  if (!hasAny) return null;
  return (
    <Card className="overflow-hidden" >
      <div className="flex items-start justify-between gap-3 border-b border-line bg-teal-50/60 px-4 py-3" data-testid="incident-card">
        <div><p className="text-xs font-medium uppercase tracking-wide text-teal-600">Hadisə araşdırması</p>
          <h4 className="text-base font-semibold">{ia.title ?? "Hadisə"}</h4></div>
        {cc ? <Badge tone="green"><CheckCircle2 className="h-3 w-3" /> Təsdiqlənmiş səbəb</Badge> : <Badge tone="amber"><HelpCircle className="h-3 w-3" /> Səbəb təsdiqlənməyib</Badge>}
      </div>
      <div className="space-y-4 p-4">
        {ia.summary && <p className="text-sm text-muted">{ia.summary}</p>}
        {cc && (
          <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-3" data-testid="confirmed-cause">
            <p className="text-xs font-semibold text-emerald-800">Təsdiqlənmiş səbəb</p>
            <p className="mt-1 text-[15px] font-medium text-ink">{cc.text}<Mk ids={cc.citation_ids} /></p>
          </div>
        )}
        {dt && (
          <div className="grid gap-3 sm:grid-cols-3">
            {dt.duration_minutes != null && <Metric icon={Clock} label="Dayanma müddəti" value={`${dt.duration_minutes} dəqiqə`} ids={dt.citation_ids} />}
            {(dt.start || dt.end) && <Metric icon={Gauge} label="Dayanma aralığı" value={`${dt.start ?? "?"} – ${dt.end ?? "?"}`} ids={dt.citation_ids} />}
          </div>
        )}
        <div className="grid gap-5 lg:grid-cols-2">
          {ia.timeline.length > 0 && (
            <div>
              <h5 className="mb-2 flex items-center gap-2 text-sm font-semibold"><Clock className="h-4 w-4 text-muted" />Hadisə xronologiyası</h5>
              <ol className="relative space-y-3 border-l-2 border-line pl-4" data-testid="timeline">
                {ia.timeline.map((it, i) => (
                  <li key={i} className="relative text-sm"><span className="absolute -left-[22px] top-1.5 h-2.5 w-2.5 rounded-full border-2 border-white bg-teal" />
                    <b className="mr-2 tabular-nums">{it.time}</b>{it.text}<Mk ids={it.citation_ids} /></li>
                ))}
              </ol>
            </div>
          )}
          <div className="space-y-4">
            <List title="İlkin əlamətlər (operator müşahidəsi)" icon={Eye} items={ia.first_symptoms} badge="ilkin" />
            <List title="Təmir və düzəldici tədbirlər" icon={Wrench} items={ia.repair_actions} />
            <List title="Əməliyyat təsiri" icon={TrendingDown} items={ia.operational_impact} />
          </div>
        </div>
        {ia.unverified_observations.length > 0 && (
          <div className="rounded-lg border border-amber-200 bg-amber-50/60 p-3"><List title="Təsdiqlənməmiş əlaqələr və müşahidələr" icon={AlertTriangle} items={ia.unverified_observations} /></div>
        )}
        {ia.evidence_gaps.length > 0 && (
          <div className="text-sm text-muted"><p className="font-medium text-ink">Çatışmayan sübutlar</p>
            <ul className="mt-1 list-disc pl-5">{ia.evidence_gaps.map((g, i) => <li key={i}>{g}</li>)}</ul></div>
        )}
      </div>
    </Card>
  );
}
