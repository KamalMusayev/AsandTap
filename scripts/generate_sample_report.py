"""Generate a report PDF from the terminal (no login/DB needed).
  python -m scripts.generate_sample_report "2026-cı ilin noyabr ayı üzrə istehsalat hesabatını qrafiklərlə hazırla." [--role manager] [--out reports/sample.pdf] [--no-llm]"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from backend.agent.factory import build_agent
from backend.reports.generator import ReportError, ReportGenerator
from backend.reports.pdf import render_pdf
from backend.reports.planner import plan_report
from config import get_settings
from config.settings import PROJECT_ROOT


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("request")
    ap.add_argument("--role", default="manager")
    ap.add_argument("--out", type=Path, default=PROJECT_ROOT / "reports/sample_report.pdf")
    ap.add_argument("--no-llm", action="store_true")
    a = ap.parse_args()
    s = get_settings()
    agent = build_agent(s, llm_disabled=a.no_llm)
    spec = plan_report(a.request, agent.ref_date, agent.tools.data_range())
    if spec.clarification:
        print("AÇIQLAMA LAZIMDIR:", spec.clarification)
        return 2
    t0 = time.perf_counter()
    try:
        doc = ReportGenerator(agent.tools, agent.llm, s, agent.ref_date).generate(spec, a.role, "sample", a.request, on_stage=lambda st: print(" stage:", st))
    except ReportError as e:
        print("XƏTA:", e.message)
        return 1
    pdf = render_pdf(doc, a.out, {"name": s.APP_NAME, "tagline": s.APP_TAGLINE}, prepared_for=f"{a.role} (CLI)")
    print(f"OK {a.out}  pages? bytes={pdf['bytes']}  generate={doc.generation['timings_ms']}  render={pdf['render_ms']}ms")
    print("title:", doc.title, "| narrative:", doc.generation["narrative_available"], "| citations:", len(doc.citations), "| calcs:", len(doc.calculations), "| charts:", len(doc.charts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
