import pytest

from backend.parsing.dataset import discover_dataset, load_page_index
from config import get_settings


@pytest.fixture(scope="session")
def ds():
    return discover_dataset(get_settings().validate_dataset_dir())


@pytest.fixture(scope="session")
def page_index(ds):
    return load_page_index(ds.page_index_path)


# ---- Stage 2 fixtures ----
from backend.ingestion.pipeline import ingest, load_outputs  # noqa: E402
from config.settings import PROJECT_ROOT  # noqa: E402


@pytest.fixture(scope="session")
def full_out(ds):
    """Full 400-page ingestion in data/processed/full (instant when inputs are unchanged)."""
    res = ingest(ds, PROJECT_ROOT / "data/processed/full")
    return {"dir": res.out_dir, "report": res.report, **load_outputs(res.out_dir)}


@pytest.fixture(scope="session")
def subset_ds(ds):
    return discover_dataset(ds.root / "QUICK_START_3_DAY_SUBSET")


# ---- Stage 3 fixtures (real BGE-M3, real index; mocks are never used for retrieval quality) ----
from backend.retrieval.factory import build_retriever, make_embedder  # noqa: E402
from config import get_settings  # noqa: E402


@pytest.fixture(scope="session")
def embedder():
    return make_embedder(get_settings())


@pytest.fixture(scope="session")
def retr(embedder):
    from backend.retrieval.factory import paths
    if not (paths(False)[1] / "manifest.json").is_file():
        pytest.skip("full index not built; run python -m scripts.build_index")
    return build_retriever(subset=False, embedder=embedder)


# ---- Stage 4 fixtures ----
from backend.agent.orchestrator import InvestigationAgent  # noqa: E402
from backend.agent.tools import AgentTools  # noqa: E402
from backend.analytics.db import AnalyticsDB  # noqa: E402


class SpyDB(AnalyticsDB):
    calls = 0

    def execute(self, *a, **k):
        SpyDB.calls += 1
        return super().execute(*a, **k)


@pytest.fixture(scope="session")
def adb():
    s = get_settings()
    return SpyDB(s.analytics_db_path, s.SQL_TIMEOUT_SECONDS, s.SQL_MAX_ROWS)


@pytest.fixture(scope="session")
def tools(retr, adb):
    return AgentTools(retr, adb, 20)


def make_agent(tools, llm):
    return InvestigationAgent(tools, llm, get_settings())
