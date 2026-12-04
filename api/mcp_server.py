"""Read-only MCP connector for AI agents (stdio transport, standard library only).

Agents can read printer alert states from the sanitized status API and query the
history database. Nothing here can write to the database, printers, or config:

* alert states come from GET requests to the status API (already sanitized, SEC-02);
* the history database is opened with ``mode=ro`` and ``PRAGMA query_only``, and an
  SQLite authorizer rejects every operation except SELECT reads (no ATTACH, PRAGMA,
  or writes);
* there is no network listener; the agent launches this process and talks over stdio.

Run inside the container:  docker exec -i clue-print python3 -m api.mcp_server
"""

import json
import logging
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

SERVER_NAME = "clue-print"
SERVER_VERSION = "1.0.0"
SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
STRUCTURED_PROTOCOLS = {"2025-06-18"}

ATTENTION_STATES = ("error", "offline", "paused")
ALERT_FIELDS = (
    "id", "name", "model", "online", "state", "job_name",
    "progress_pct", "remaining_mins", "alerts", "last_updated",
)
ALERT_EVENT_TYPES = ("offline", "paused", "print_failed", "print_stopped", "print_interrupted")

MAX_QUERY_CHARS = 5000
MAX_ROWS = 500
QUERY_TIMEOUT_SECONDS = 5.0
HTTP_TIMEOUT_SECONDS = 5.0

logger = logging.getLogger("clue_print.mcp")

INSTRUCTIONS = (
    "Read-only access to the clue-print Bambu print farm dashboard. "
    "Use get_alert_states for printers that currently need attention (error, offline, paused). "
    "Use recent_alert_events for alert history and query_history_database for any other "
    "question about print runs, events, samples, or current state; call "
    "get_database_schema first. Timestamps are UTC ISO-8601 text. This connector cannot "
    "control printers or change any data."
)

_READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True,
              "openWorldHint": False}

TOOLS = [
    {
        "name": "get_alert_states",
        "title": "Printer alert states",
        "description": (
            "Current alert state of the print farm: counts of online, offline, error and "
            "paused printers, plus the printers needing attention (error, offline or paused). "
            "Set include_all to also list healthy printers."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_all": {
                    "type": "boolean",
                    "description": "Include printers that do not need attention.",
                    "default": False,
                },
            },
            "additionalProperties": False,
        },
        "annotations": _READ_ONLY,
    },
    {
        "name": "recent_alert_events",
        "title": "Recent alert events",
        "description": (
            "Alert events from the history database (offline, paused, print_failed, "
            "print_stopped, print_interrupted), newest first."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "hours": {"type": "integer", "minimum": 1, "maximum": 8760, "default": 24,
                          "description": "Look-back window in hours."},
                "printer_id": {"type": "integer", "minimum": 1,
                               "description": "Only this printer."},
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_ROWS, "default": 100},
            },
            "additionalProperties": False,
        },
        "annotations": _READ_ONLY,
    },
    {
        "name": "get_database_schema",
        "title": "History database schema",
        "description": "Tables, columns and indexes of the read-only history database.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": _READ_ONLY,
    },
    {
        "name": "query_history_database",
        "title": "Query history database (read-only)",
        "description": (
            "Run one read-only SQL SELECT (or WITH ... SELECT) against the history database. "
            "Tables: print_runs, printer_events, printer_samples, printer_state. Use ? "
            f"placeholders with params. Returns at most {MAX_ROWS} rows; writes, PRAGMA and "
            "ATTACH are rejected."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "sql": {"type": "string", "maxLength": MAX_QUERY_CHARS},
                "params": {
                    "type": "array",
                    "items": {"type": ["string", "number", "integer", "boolean", "null"]},
                    "default": [],
                },
                "max_rows": {"type": "integer", "minimum": 1, "maximum": MAX_ROWS,
                             "default": 100},
            },
            "required": ["sql"],
            "additionalProperties": False,
        },
        "annotations": _READ_ONLY,
    },
]


class ToolError(Exception):
    """An error reported to the agent as a tool result rather than a protocol error."""


def status_api_url():
    return os.environ.get("CLUE_PRINT_STATUS_URL", "http://127.0.0.1:5001").rstrip("/")


def history_db_path():
    return os.environ.get("HISTORY_DB_PATH", "/app/data/history.sqlite3")


def fetch_printers():
    request = urllib.request.Request(
        status_api_url() + "/api/status/printers",
        method="GET",
        headers={"Accept": "application/json", "User-Agent": "clue-print-mcp"},
    )
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError):
        raise ToolError("The status API is unreachable; the dashboard may be starting.") from None
    if not isinstance(payload, list):
        raise ToolError("The status API returned an unexpected response.")
    return payload


def get_alert_states(include_all=False):
    printers = fetch_printers()
    counts = {"total": len(printers), "online": 0, "offline": 0, "error": 0, "paused": 0,
              "printing": 0}
    attention, others = [], []
    for printer in printers:
        state = printer.get("state")
        if printer.get("online"):
            counts["online"] += 1
        if state in counts and state != "online":
            counts[state] += 1
        entry = {key: printer.get(key) for key in ALERT_FIELDS}
        if state in ATTENTION_STATES:
            entry["needs_attention"] = True
            attention.append(entry)
        else:
            entry["needs_attention"] = False
            others.append(entry)
    order = {state: index for index, state in enumerate(ATTENTION_STATES)}
    attention.sort(key=lambda item: (order[item["state"]], str(item.get("name") or "")))
    result = {
        "summary": dict(counts, needs_attention=len(attention)),
        "attention_states": list(ATTENTION_STATES),
        "printers_needing_attention": attention,
    }
    if include_all:
        result["other_printers"] = others
    return result


_ALLOWED_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
}
# SQLITE_RECURSIVE (WITH RECURSIVE) is 33; older Python builds lack the constant.
_ALLOWED_ACTIONS.add(getattr(sqlite3, "SQLITE_RECURSIVE", 33))


def _authorizer(action, arg1, arg2, db_name, trigger):
    if action == sqlite3.SQLITE_PRAGMA:
        # Only the read-only table_info pragma (used by pragma_table_info) is allowed.
        if (arg1 or "").lower() == "table_info" and arg2 is not None:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_UPDATE and (arg1 or "").lower() == "sqlite_master" and trigger is None:
        # SQLite < 3.4x reports an internal sqlite_master check while preparing
        # pragma_table_info. Real writes still fail: mode=ro and query_only are set.
        return sqlite3.SQLITE_OK
    if action not in _ALLOWED_ACTIONS:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() == "load_extension":
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def open_read_only_database():
    path = os.path.abspath(history_db_path())
    if not os.path.isfile(path):
        raise ToolError("The history database does not exist yet.")
    uri = "file:" + urllib.parse.quote(path.replace("\\", "/")) + "?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=5, check_same_thread=False)
        connection.execute("PRAGMA query_only = ON")
    except sqlite3.Error:
        raise ToolError("The history database could not be opened.") from None
    connection.set_authorizer(_authorizer)
    return connection


def _json_value(value):
    if isinstance(value, bytes):
        return value.hex()
    return value


def run_query(sql, params=(), max_rows=100):
    if not isinstance(sql, str) or not sql.strip():
        raise ToolError("sql must be a non-empty string.")
    if len(sql) > MAX_QUERY_CHARS:
        raise ToolError(f"sql must be {MAX_QUERY_CHARS} characters or fewer.")
    if not isinstance(params, (list, tuple)) or any(
        isinstance(value, (dict, list)) for value in params
    ):
        raise ToolError("params must be a list of scalar values.")
    max_rows = max(1, min(int(max_rows), MAX_ROWS))

    connection = open_read_only_database()
    deadline = time.monotonic() + QUERY_TIMEOUT_SECONDS
    connection.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10000)
    try:
        cursor = connection.execute(sql, list(params))
        if cursor.description is None:
            raise ToolError("Only SELECT queries are allowed.")
        columns = [column[0] for column in cursor.description]
        rows = cursor.fetchmany(max_rows + 1)
    except sqlite3.DatabaseError as error:
        message = str(error)
        if "not authorized" in message or "readonly" in message or "read-only" in message:
            raise ToolError("Only read-only SELECT queries are allowed.") from None
        if "interrupted" in message:
            raise ToolError(f"Query exceeded {QUERY_TIMEOUT_SECONDS:g} seconds.") from None
        raise ToolError(f"SQL error: {message}") from None
    except sqlite3.Warning as error:
        raise ToolError(f"SQL error: {error}") from None
    finally:
        connection.close()
    truncated = len(rows) > max_rows
    rows = rows[:max_rows]
    return {
        "columns": columns,
        "rows": [dict(zip(columns, map(_json_value, row))) for row in rows],
        "row_count": len(rows),
        "truncated": truncated,
    }


def get_database_schema():
    result = run_query(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE name NOT LIKE 'sqlite_%' ORDER BY type DESC, name",
        max_rows=MAX_ROWS,
    )
    tables = {}
    indexes = []
    for row in result["rows"]:
        if row["type"] == "table":
            tables[row["name"]] = {"sql": row["sql"], "columns": []}
        elif row["type"] == "index":
            indexes.append({"name": row["name"], "table": row["tbl_name"]})
    for name, table in tables.items():
        info = run_query(
            "SELECT name, type, \"notnull\" AS not_null, pk FROM pragma_table_info(?)",
            [name], max_rows=MAX_ROWS,
        )
        table["columns"] = info["rows"]
    return {
        "tables": tables,
        "indexes": indexes,
        "notes": "Timestamps are UTC ISO-8601 text. The database holds no credentials, "
                 "serials, or IP addresses (OPS-06).",
    }


def recent_alert_events(hours=24, printer_id=None, limit=100):
    hours = max(1, min(int(hours), 8760))
    limit = max(1, min(int(limit), MAX_ROWS))
    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - hours * 3600))
    placeholders = ",".join("?" for _ in ALERT_EVENT_TYPES)
    sql = (
        "SELECT id, occurred_at, printer_id, printer_name, model, event_type, state, "
        "job_name, progress_pct, job_run_id FROM printer_events "
        f"WHERE event_type IN ({placeholders}) AND occurred_at >= ?"
    )
    params = list(ALERT_EVENT_TYPES) + [since]
    if printer_id is not None:
        sql += " AND printer_id = ?"
        params.append(int(printer_id))
    sql += " ORDER BY occurred_at DESC, id DESC"
    result = run_query(sql, params, max_rows=limit)
    return {"since_utc": since, "event_types": list(ALERT_EVENT_TYPES),
            "events": result["rows"], "truncated": result["truncated"]}


def _validate_arguments(tool, arguments):
    schema = tool["inputSchema"]
    properties = schema.get("properties", {})
    if not isinstance(arguments, dict):
        raise ToolError("arguments must be an object.")
    unknown = set(arguments) - set(properties)
    if unknown:
        raise ToolError(f"Unknown argument(s): {', '.join(sorted(unknown))}.")
    for name in schema.get("required", []):
        if name not in arguments:
            raise ToolError(f"Missing required argument: {name}.")
    for name, value in arguments.items():
        spec = properties[name]
        expected = spec.get("type")
        if expected == "integer" and (isinstance(value, bool) or not isinstance(value, int)):
            raise ToolError(f"{name} must be an integer.")
        if expected == "boolean" and not isinstance(value, bool):
            raise ToolError(f"{name} must be a boolean.")
        if expected == "string" and not isinstance(value, str):
            raise ToolError(f"{name} must be a string.")
        if expected == "array" and not isinstance(value, list):
            raise ToolError(f"{name} must be an array.")
        if expected == "integer" and not spec.get("minimum", value) <= value <= spec.get(
            "maximum", value
        ):
            raise ToolError(
                f"{name} must be between {spec.get('minimum')} and {spec.get('maximum')}."
            )


HANDLERS = {
    "get_alert_states": lambda args: get_alert_states(**args),
    "recent_alert_events": lambda args: recent_alert_events(**args),
    "get_database_schema": lambda args: get_database_schema(),
    "query_history_database": lambda args: run_query(
        args["sql"], args.get("params", []), args.get("max_rows", 100)
    ),
}


class McpServer:
    def __init__(self):
        self.protocol_version = SUPPORTED_PROTOCOLS[0]

    def handle(self, message):
        """Return a JSON-RPC response dict, or None for notifications."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(None, -32600, "Invalid Request")
        method = message.get("method")
        request_id = message.get("id")
        is_notification = "id" not in message
        if not isinstance(method, str):
            return None if is_notification else _error(request_id, -32600, "Invalid Request")
        params = message.get("params") or {}
        if is_notification:
            return None
        try:
            if method == "initialize":
                return _result(request_id, self._initialize(params))
            if method == "ping":
                return _result(request_id, {})
            if method == "tools/list":
                return _result(request_id, {"tools": TOOLS})
            if method == "tools/call":
                return _result(request_id, self._call_tool(params))
            if method in ("resources/list", "prompts/list"):
                key = method.split("/")[0]
                return _result(request_id, {key: []})
            return _error(request_id, -32601, f"Method not found: {method}")
        except _InvalidParams as error:
            return _error(request_id, -32602, str(error))
        except Exception:
            logger.exception("Unhandled MCP error")
            return _error(request_id, -32603, "Internal error")

    def _initialize(self, params):
        requested = params.get("protocolVersion") if isinstance(params, dict) else None
        self.protocol_version = (
            requested if requested in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
        )
        return {
            "protocolVersion": self.protocol_version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "title": "clue-print (read-only)",
                           "version": SERVER_VERSION},
            "instructions": INSTRUCTIONS,
        }

    def _call_tool(self, params):
        if not isinstance(params, dict) or not isinstance(params.get("name"), str):
            raise _InvalidParams("params.name is required")
        tool = next((item for item in TOOLS if item["name"] == params["name"]), None)
        if tool is None:
            raise _InvalidParams(f"Unknown tool: {params['name']}")
        arguments = params.get("arguments") or {}
        try:
            _validate_arguments(tool, arguments)
            data = HANDLERS[tool["name"]](arguments)
        except ToolError as error:
            return {"content": [{"type": "text", "text": str(error)}], "isError": True}
        result = {
            "content": [{"type": "text", "text": json.dumps(data, indent=2, default=str)}],
            "isError": False,
        }
        if self.protocol_version in STRUCTURED_PROTOCOLS:
            result["structuredContent"] = data
        return result


class _InvalidParams(Exception):
    pass


def _result(request_id, result):
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id, code, message):
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def serve(stdin=None, stdout=None):
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    server = McpServer()
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        batch = False
        try:
            message = json.loads(line)
        except ValueError:
            responses = [_error(None, -32700, "Parse error")]
        else:
            if isinstance(message, list) and message:
                batch = True
                responses = [server.handle(item) for item in message]
            elif isinstance(message, list):
                responses = [_error(None, -32600, "Invalid Request")]
            else:
                responses = [server.handle(message)]
        responses = [response for response in responses if response is not None]
        if not responses:
            continue
        payload = responses if batch else responses[0]
        stdout.write(json.dumps(payload, separators=(",", ":"), default=str) + "\n")
        stdout.flush()


def main():
    # stdout carries the protocol; diagnostics go to stderr only.
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr,
                        format="%(levelname)s %(name)s: %(message)s")
    try:
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    except AttributeError:
        pass
    serve()


if __name__ == "__main__":
    main()
