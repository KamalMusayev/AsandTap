"""Ask the agent from the terminal.  python -m scripts.ask "sual" [--role manager] [--json] [--no-llm]"""
from __future__ import annotations

import argparse
import json
import sys

from backend.agent.factory import build_agent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("question")
    ap.add_argument("--role", default="manager", help="DEMO ONLY: not authentication")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-llm", action="store_true")
    a = ap.parse_args()
    r = build_agent(llm_disabled=a.no_llm).ask(a.question, a.role)
    if a.json:
        print(r.model_dump_json(indent=1))
        return 0
    print(f"[{r.intent}/{r.answer_format}] {r.execution_metadata['timings_ms']}")
    print(r.answer or "(cavab yoxdur)")
    for c in r.citations:
        print(f" [{c.citation_id}] {c.source_file} s.{c.page_number} {c.record_id} ({c.reliability}) {c.evidence_id}")
    for w in r.warnings:
        print(" !", w.code, "-", w.message)
    return 0


if __name__ == "__main__":
    sys.exit(main())
