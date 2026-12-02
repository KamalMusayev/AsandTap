from __future__ import annotations

from backend.agent.orchestrator import InvestigationAgent
from backend.agent.tools import AgentTools
from backend.analytics.db import AnalyticsDB, AnalyticsDBError
from backend.llm.base import LLMClient, LLMError
from backend.llm.factory import make_llm
from backend.retrieval.factory import build_retriever
from config import Settings, get_settings


def build_agent(settings: Settings | None = None, *, retriever=None, llm: LLMClient | None = None,
                llm_disabled: bool = False) -> InvestigationAgent:
    s = settings or get_settings()
    retriever = retriever or build_retriever(settings=s)
    try:
        db = AnalyticsDB(s.analytics_db_path, s.SQL_TIMEOUT_SECONDS, s.SQL_MAX_ROWS)
    except AnalyticsDBError:
        db = None
    err = None
    if llm is None and not llm_disabled:
        try:
            llm = make_llm(s)
        except LLMError as e:
            err = str(e)
    return InvestigationAgent(AgentTools(retriever, db, s.RETRIEVAL_CANDIDATES), llm, s, err)
