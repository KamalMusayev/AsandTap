import { useEffect, useState, type ReactNode } from "react";
import { AlertTriangle, Info, XCircle } from "lucide-react";
import type { UiWarning } from "../lib/format";
import { LOGO_ALT, LOGO_FULL, LOGO_SMALL } from "../lib/brand";

/** Official AsandTap logo. Square image: width = height, object-contain, no extra background/ring/crop. */
export function Logo({ size = 36, large = false, className = "" }: { size?: number; large?: boolean; className?: string }) {
  return <img src={large || size > 56 ? LOGO_FULL : LOGO_SMALL} width={size} height={size} alt={LOGO_ALT} data-testid="logo" draggable={false}
    className={`shrink-0 select-none object-contain ${className}`} style={{ width: size, height: size }} />;
}

/** Quiet notes: errors/warnings are one plain line each; informational notes are collapsed. */
export function WarningList({ items }: { items: UiWarning[] }) {
  if (!items.length) return null;
  const loud = items.filter((w) => w.level !== "info"), quiet = items.filter((w) => w.level === "info");
  return (
    <div className="space-y-1" aria-label="Xəbərdarlıqlar">
      {loud.map((w) => {
        const Icon = w.level === "error" ? XCircle : AlertTriangle;
        return <p key={w.code + w.text} className={`flex items-start gap-1.5 text-[13px] ${w.level === "error" ? "text-red-700" : "text-amber-800"}`}><Icon className="mt-0.5 h-3.5 w-3.5 shrink-0" />{w.text}</p>;
      })}
      {quiet.length > 0 && (
        <details className="text-xs text-muted"><summary className="inline-flex cursor-pointer select-none items-center gap-1 hover:text-ink"><Info className="h-3 w-3" />Qeydlər ({quiet.length})</summary>
          <ul className="mt-1 list-disc space-y-0.5 pl-5">{quiet.map((w) => <li key={w.code + w.text}>{w.text}</li>)}</ul></details>
      )}
    </div>
  );
}

export function Card({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <div className={`rounded-xl border border-line bg-surface shadow-card ${className}`}>{children}</div>;
}

export function Badge({ children, tone = "slate" }: { children: ReactNode; tone?: "slate" | "teal" | "amber" | "green" | "navy" }) {
  const t = { slate: "bg-slate-100 text-slate-600", teal: "bg-teal-50 text-teal-600", amber: "bg-amber-100 text-amber-800", green: "bg-emerald-50 text-emerald-700", navy: "bg-navy text-white" }[tone];
  return <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${t}`}>{children}</span>;
}

export function useElapsed(since: number | null): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (since === null) return;
    const iv = setInterval(() => setNow(Date.now()), 200);
    return () => clearInterval(iv);
  }, [since]);
  return since === null ? 0 : now - since;
}
