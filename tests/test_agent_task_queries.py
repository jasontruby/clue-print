import re
from pathlib import Path

import pytest

from api import mcp_server
from app.history_store import HistoryStore
from tests.test_history_store import status, wait_for_writes

GUIDE = Path(__file__).resolve().parents[1] / "docs" / "AGENT_TASKS.md"
QUERIES = re.findall(r"```sql\n(.*?)```", GUIDE.read_text(encoding="utf-8"), re.S)
# Queries that are expected to return nothing for the seeded farm (every printer is busy).
EMPTY_OK = {"idle printers"}


def _heading_before(sql):
    text = GUIDE.read_text(encoding="utf-8")
    return re.findall(r"^### \d+\. (.+)$", text[: text.index(sql)], re.M)[-1].lower()


@pytest.fixture(scope="module")
def seeded_db(tmp_path_factory):
    database = tmp_path_factory.mktemp("agent") / "history.sqlite3"
    store = HistoryStore(database, active_sample_seconds=3600)
    assert store.start()
    timeline = [
        status(id=1, name="Alpha"),
        status(id=1, name="Alpha", state="finished", progress_pct=100, remaining_mins=0),
        status(id=1, name="Alpha", state="idle", job_name=None, progress_pct=0),
        status(id=1, name="Alpha"),
        status(id=1, name="Alpha", state="finished", progress_pct=100, remaining_mins=0),
        status(id=2, name="Bravo", model="X1E"),
        status(id=2, name="Bravo", model="X1E", state="error", progress_pct=40),
        status(id=3, name="Charlie", model="H2D", nozzle_temp=195),
        status(id=4, name="Delta", model="P1S", job_name="bracket_v3.3mf"),
        status(id=4, name="Delta", model="P1S", online=False, state="offline"),
        status(id=4, name="Delta", model="P1S", state="idle", job_name=None),
    ]
    try:
        for sample in timeline:
            store.submit(sample)
            wait_for_writes(store)
    finally:
        store.close()
    return database


def test_guide_has_examples():
    assert len(QUERIES) >= 12


@pytest.mark.parametrize("sql", QUERIES, ids=[_heading_before(q) for q in QUERIES])
def test_every_guide_query_runs_read_only(seeded_db, monkeypatch, sql):
    monkeypatch.setenv("HISTORY_DB_PATH", str(seeded_db))
    params = []
    if "?" in sql:
        params = [1] if "job_run_id" in sql else ["%bracket_v3%"]
    result = mcp_server.run_query(sql, params)
    if _heading_before(sql) not in EMPTY_OK:
        assert result["row_count"] > 0, result
