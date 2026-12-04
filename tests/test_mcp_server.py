import io
import json
import sqlite3
from contextlib import closing

import pytest

from api import mcp_server
from app.history_store import HistoryStore
from tests.test_history_store import status, wait_for_writes


@pytest.fixture
def history_db(tmp_path, monkeypatch):
    database = tmp_path / "history.sqlite3"
    store = HistoryStore(database, active_sample_seconds=3600)
    assert store.start()
    try:
        store.submit(status())
        wait_for_writes(store)
        store.submit(status(state="paused", progress_pct=35))
        wait_for_writes(store)
        store.submit(status(state="offline", online=False))
        wait_for_writes(store)
    finally:
        store.close()
    monkeypatch.setenv("HISTORY_DB_PATH", str(database))
    return database


def rpc(lines):
    stdin = io.StringIO("".join(json.dumps(line) + "\n" for line in lines))
    stdout = io.StringIO()
    mcp_server.serve(stdin, stdout)
    return [json.loads(line) for line in stdout.getvalue().splitlines()]


def call(name, arguments=None):
    responses = rpc([
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                    "clientInfo": {"name": "test", "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": name, "arguments": arguments or {}}},
    ])
    assert [response["id"] for response in responses] == [1, 2]
    return responses[1]["result"]


def test_handshake_lists_only_read_only_tools():
    responses = rpc([
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "printers/stop"},
    ])
    assert responses[0]["result"]["protocolVersion"] == "2024-11-05"
    tools = responses[1]["result"]["tools"]
    assert {tool["name"] for tool in tools} == {
        "get_alert_states", "recent_alert_events", "get_database_schema",
        "query_history_database",
    }
    assert all(tool["annotations"]["readOnlyHint"] for tool in tools)
    assert responses[2]["error"]["code"] == -32601


def test_alert_states_report_only_alert_fields(monkeypatch):
    printers = [
        {"id": 1, "name": "B", "model": "P1S", "online": True, "state": "printing",
         "job_name": "a.3mf", "progress_pct": 10, "nozzle_temp": 220, "ams_slots": []},
        {"id": 2, "name": "A", "model": "X1C", "online": False, "state": "offline"},
        {"id": 3, "name": "C", "model": "P1S", "online": True, "state": "error",
         "alerts": ["HMS"]},
        {"id": 4, "name": "D", "model": "P1S", "online": True, "state": "paused"},
    ]
    monkeypatch.setattr(mcp_server, "fetch_printers", lambda: printers)

    result = call("get_alert_states")["structuredContent"]

    assert result["summary"] == {"total": 4, "online": 3, "offline": 1, "error": 1,
                                 "paused": 1, "printing": 1, "needs_attention": 3}
    assert [p["id"] for p in result["printers_needing_attention"]] == [3, 2, 4]
    assert "other_printers" not in result
    assert all("nozzle_temp" not in p for p in result["printers_needing_attention"])

    everything = call("get_alert_states", {"include_all": True})["structuredContent"]
    assert [p["id"] for p in everything["other_printers"]] == [1]


def test_unreachable_status_api_is_a_tool_error(monkeypatch):
    monkeypatch.setenv("CLUE_PRINT_STATUS_URL", "http://127.0.0.1:9")
    result = call("get_alert_states")
    assert result["isError"] is True
    assert "unreachable" in result["content"][0]["text"]


def test_select_queries_and_alert_events_read_history(history_db):
    result = call("query_history_database", {
        "sql": "SELECT state FROM printer_samples WHERE printer_id = ? ORDER BY id",
        "params": [1], "max_rows": 2,
    })["structuredContent"]
    assert result["rows"] == [{"state": "printing"}, {"state": "paused"}]
    assert result["truncated"] is True

    recursive = call("query_history_database", {
        "sql": "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n WHERE x<3) "
               "SELECT count(*) AS c FROM n",
    })["structuredContent"]
    assert recursive["rows"] == [{"c": 3}]

    events = call("recent_alert_events", {"hours": 1})["structuredContent"]["events"]
    assert [event["event_type"] for event in events] == ["offline", "paused"]

    schema = call("get_database_schema")["structuredContent"]
    assert {"print_runs", "printer_events", "printer_samples", "printer_state"} <= set(
        schema["tables"]
    )
    assert any(column["name"] == "job_name" for column in
               schema["tables"]["print_runs"]["columns"])


@pytest.mark.parametrize("sql", [
    "DELETE FROM printer_events",
    "UPDATE print_runs SET outcome = 'completed'",
    "INSERT INTO printer_state (printer_id) VALUES (99)",
    "DROP TABLE print_runs",
    "CREATE TABLE x (y)",
    "PRAGMA query_only = OFF",
    "ATTACH DATABASE ':memory:' AS other",
    "SELECT load_extension('x')",
    "SELECT 1; DELETE FROM printer_events",
    "UPDATE sqlite_master SET sql = 'x' WHERE name = 'print_runs'",
])
def test_database_rejects_anything_but_reads(history_db, sql):
    before = history_db.read_bytes()
    result = call("query_history_database", {"sql": sql})
    assert result["isError"] is True
    assert history_db.read_bytes() == before
    with closing(sqlite3.connect(history_db)) as connection:
        assert connection.execute("SELECT count(*) FROM printer_events").fetchone()[0] > 0


def test_authorizer_allows_only_the_internal_schema_check():
    # Older SQLite (e.g. 3.40 in the image) reports this while preparing pragma_table_info.
    assert mcp_server._authorizer(sqlite3.SQLITE_UPDATE, "sqlite_master", "sql", "main", None) == sqlite3.SQLITE_OK
    assert mcp_server._authorizer(sqlite3.SQLITE_UPDATE, "print_runs", "outcome", "main", None) == sqlite3.SQLITE_DENY
    assert mcp_server._authorizer(sqlite3.SQLITE_PRAGMA, "writable_schema", None, None, None) == sqlite3.SQLITE_DENY


def test_invalid_arguments_are_rejected(history_db):
    assert call("query_history_database", {"sql": "SELECT 1", "extra": 1})["isError"]
    assert call("recent_alert_events", {"hours": 0})["isError"]
    assert call("query_history_database", {"sql": "SELECT ?", "params": [{"a": 1}]})["isError"]
