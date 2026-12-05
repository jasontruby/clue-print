# Agent tasks for the clue-print MCP connector

This guide is for AI agents (Grok, Gemini, Claude, ChatGPT/Codex) using the
read-only clue-print MCP connector (`api/mcp_server.py`). It covers how each agent
connects and which tasks the connector can and cannot do, with tested example
prompts and SQL.

The connector has four tools. None of them can change anything:

| Tool | What it reads |
|---|---|
| `get_alert_states` | Live farm status from the sanitized status API: counts plus printers in `error`, `offline` or `paused`. |
| `recent_alert_events` | Alert events from history: `offline`, `paused`, `print_failed`, `print_stopped`, `print_interrupted`. |
| `get_database_schema` | Tables and columns of the history database. |
| `query_history_database` | One `SELECT`/`WITH` query, at most 500 rows, 5-second limit. |

History tables:
- `print_runs`: one row per print. `outcome` is `in_progress`, `completed`, `failed`, `stopped`, `interrupted` or `replaced`.
- `printer_events`: state changes. `event_type` is `online`, `offline`, `print_started`, `paused`, `resumed`, `print_completed`, `print_failed`, `print_stopped`, `print_interrupted` or `state_changed`.
- `printer_samples`: periodic progress, temperatures, `remaining_mins` and AMS slots.
- `printer_state`: the latest known state of each printer.

All timestamps are UTC ISO-8601 text. The database holds no IP addresses, serials or
access codes.

## How Grok works with MCP servers

Grok reaches MCP servers in two different ways. Only the first fits this farm.

1. **Grok Build (terminal UI and Agents Window): use this.** Grok Build runs on a
   computer and launches **local stdio** servers itself, the same way Claude Code
   or Gemini CLI does. Tools show up namespaced as `clue-print__get_alert_states`.
   It also reads `.mcp.json`, `~/.claude.json` and `.cursor/mcp.json`, so one
   existing config can serve several agents.
   ([docs](https://docs.grok.com/build/features/mcp-servers))
2. **xAI API "Remote MCP tools" (`api.x.ai/v1/responses`, the xAI SDK, and grok.com
   bots built on it): do not use.** xAI's cloud connects to the server, so it only
   accepts a `server_url` using Streamable HTTP or SSE that xAI's servers can
   reach over the internet. ([docs](https://docs.x.ai/developers/tools/remote-mcp))
   The connector is stdio-only and opens no port. Publishing it would break the
   rule against exposing the dashboard to the public internet (CONSTRAINTS.md), so
   cloud-hosted Grok bots cannot use it.

The same split applies to the others: desktop and command-line agents launch the
connector locally, while cloud chat apps need a network endpoint. The ChatGPT
section below covers OpenAI's tunnel option.

## Connecting each agent

Every agent runs the same command on the Beelink (or on the Pi):

```
docker exec -i clue-print python3 -m api.mcp_server
```

From another computer, wrap it in SSH:
`ssh <user>@<dashboard-host> docker exec -i clue-print python3 -m api.mcp_server`
(use `sudo docker` on the Pi). The README's AGENT CONNECTOR (MCP) section covers this.

### Grok Build

```bash
grok mcp add clue-print -- docker exec -i clue-print python3 -m api.mcp_server
grok mcp doctor clue-print
```

Or in `~/.grok/config.toml`:

```toml
[mcp_servers.clue-print]
command = "docker"
args = ["exec", "-i", "clue-print", "python3", "-m", "api.mcp_server"]
```

In the TUI, `/mcps` shows the server and lets you toggle it.

### Gemini CLI

```bash
gemini mcp add clue-print docker exec -i clue-print python3 -m api.mcp_server
```

Or in `~/.gemini/settings.json`:

```json
{
  "mcpServers": {
    "clue-print": {
      "command": "docker",
      "args": ["exec", "-i", "clue-print", "python3", "-m", "api.mcp_server"]
    }
  }
}
```

Because every tool is read-only, you can trust it to skip confirmations by adding
`"trust": true`.

### Claude (Claude Code and Claude Desktop)

```bash
claude mcp add clue-print -- docker exec -i clue-print python3 -m api.mcp_server
```

For Claude Desktop, add the same `mcpServers` block shown for Gemini to
`claude_desktop_config.json` and restart the app.

### ChatGPT and Codex

- **Codex CLI and the Codex IDE extension** launch stdio servers locally:

  ```bash
  codex mcp add clue-print -- docker exec -i clue-print python3 -m api.mcp_server
  ```

  or add a `[mcp_servers.clue-print]` table to `~/.codex/config.toml`. The Grok
  example above has the same shape.
- **ChatGPT (web and desktop chat)** only calls remote connectors. OpenAI's Secure
  MCP Tunnel can forward a private stdio server over an outbound-only connection,
  without opening a firewall port
  ([docs](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels)). Farm
  history would then pass through OpenAI's cloud. That is a data-sharing decision,
  so get the owner's approval before setting it up. It is not configured here.

## Popular tasks

Each task gives a prompt you can paste into any connected agent, the tools it
should use, and the SQL it should roughly arrive at. Every query below has been
run against the connector (see "Checking the examples").

### 1. What needs attention right now?

> "Which printers need attention right now, and why?"

Tool: `get_alert_states`. The agent lists the printers in error, offline or
paused, with their names, models and error text. No SQL is needed.

### 2. Shift handoff summary

> "Write a shift handoff for the last 12 hours: current alerts, what finished,
> what failed, and anything that went offline."

Tools: `get_alert_states`, `recent_alert_events` (`hours: 12`), then:

```sql
SELECT printer_name, job_name, outcome, started_at, ended_at, last_progress_pct
FROM print_runs
WHERE ended_at >= strftime('%Y-%m-%dT%H:%M:%S', 'now', '-12 hours')
ORDER BY ended_at DESC
```

### 3. What finishes next?

> "Which prints finish in the next hour so someone can unload them?"

```sql
SELECT s.printer_name, s.job_name, s.progress_pct, s.remaining_mins
FROM printer_state AS st
JOIN printer_samples AS s
  ON s.id = (SELECT id FROM printer_samples
             WHERE printer_id = st.printer_id
             ORDER BY observed_at DESC LIMIT 1)
WHERE st.state = 'printing' AND s.remaining_mins <= 60
ORDER BY s.remaining_mins
```

### 4. Failure rate by printer

> "Rank printers by failure rate over the last 30 days."

```sql
SELECT printer_name, model,
       COUNT(*) AS runs,
       SUM(outcome = 'failed') AS failed,
       ROUND(100.0 * SUM(outcome = 'failed') / COUNT(*), 1) AS failure_pct
FROM print_runs
WHERE started_at >= strftime('%Y-%m-%dT%H:%M:%S', 'now', '-30 days')
  AND outcome <> 'in_progress'
GROUP BY printer_id
ORDER BY failure_pct DESC, runs DESC
```

### 5. Failure rate by model

> "Do any printer models fail more often than others?"

```sql
SELECT model,
       COUNT(*) AS runs,
       ROUND(100.0 * SUM(outcome = 'failed') / COUNT(*), 1) AS failure_pct,
       ROUND(100.0 * SUM(outcome = 'interrupted') / COUNT(*), 1) AS interrupted_pct
FROM print_runs
WHERE outcome <> 'in_progress'
GROUP BY model
ORDER BY failure_pct DESC
```

### 6. Flaky network connections

> "Which printers dropped offline most often this week?"

Tool: `recent_alert_events` (`hours: 168`), or:

```sql
SELECT printer_name, COUNT(*) AS offline_events, MAX(occurred_at) AS last_offline
FROM printer_events
WHERE event_type = 'offline'
  AND occurred_at >= strftime('%Y-%m-%dT%H:%M:%S', 'now', '-7 days')
GROUP BY printer_id
ORDER BY offline_events DESC
```

### 7. Prints lost to power or network drops

> "List prints that were interrupted in the last 30 days."

```sql
SELECT printer_name, job_name, started_at, ended_at, last_progress_pct
FROM print_runs
WHERE outcome = 'interrupted'
  AND started_at >= strftime('%Y-%m-%dT%H:%M:%S', 'now', '-30 days')
ORDER BY ended_at DESC
```

### 8. Utilization

> "How many hours did each printer spend printing in the last 7 days?"

```sql
SELECT printer_name, model,
       ROUND(SUM((julianday(COALESCE(ended_at, strftime('%Y-%m-%dT%H:%M:%S', 'now')))
                  - julianday(started_at)) * 24), 1) AS print_hours,
       COUNT(*) AS runs
FROM print_runs
WHERE started_at >= strftime('%Y-%m-%dT%H:%M:%S', 'now', '-7 days')
GROUP BY printer_id
ORDER BY print_hours DESC
```

### 9. Idle printers

> "Which printers haven't started a print in the last 24 hours?"

```sql
SELECT st.printer_name, st.model, st.state, MAX(r.started_at) AS last_print_started
FROM printer_state AS st
LEFT JOIN print_runs AS r ON r.printer_id = st.printer_id
GROUP BY st.printer_id
HAVING last_print_started IS NULL
    OR last_print_started < strftime('%Y-%m-%dT%H:%M:%S', 'now', '-24 hours')
ORDER BY last_print_started
```

### 10. Temperature anomalies

> "Were any nozzles or beds more than 10 °C off target while printing today?"

```sql
SELECT printer_name, observed_at, job_name,
       nozzle_temp, nozzle_target, bed_temp, bed_target
FROM printer_samples
WHERE state = 'printing'
  AND observed_at >= strftime('%Y-%m-%dT00:00:00', 'now')
  AND (ABS(nozzle_temp - nozzle_target) > 10 OR ABS(bed_temp - bed_target) > 10)
ORDER BY observed_at DESC
```

### 11. Job lookup

> "When was 'bracket_v3' last printed, on which printer, and did it succeed?"

Use a `?` placeholder with `params: ["%bracket_v3%"]`:

```sql
SELECT printer_name, model, started_at, ended_at, outcome
FROM print_runs
WHERE job_name LIKE ?
ORDER BY started_at DESC
LIMIT 10
```

### 12. Typical print time per job

> "How long does each recurring job usually take? I'm planning tomorrow's queue."

```sql
SELECT job_name, COUNT(*) AS completed_runs,
       ROUND(AVG((julianday(ended_at) - julianday(started_at)) * 24 * 60)) AS avg_minutes,
       ROUND(MAX((julianday(ended_at) - julianday(started_at)) * 24 * 60)) AS max_minutes
FROM print_runs
WHERE outcome = 'completed' AND job_name IS NOT NULL
GROUP BY job_name
HAVING completed_runs >= 2
ORDER BY completed_runs DESC
```

### 13. Daily output report

> "Chart completed versus failed prints per day for the last two weeks."

```sql
SELECT substr(ended_at, 1, 10) AS day,
       SUM(outcome = 'completed') AS completed,
       SUM(outcome = 'failed') AS failed,
       SUM(outcome IN ('stopped', 'interrupted')) AS stopped_or_interrupted
FROM print_runs
WHERE ended_at >= strftime('%Y-%m-%dT%H:%M:%S', 'now', '-14 days')
GROUP BY day
ORDER BY day
```

### 14. One print's timeline

> "Show what happened during run 412."

Use `params: [412]`:

```sql
SELECT occurred_at, event_type, state, progress_pct
FROM printer_events
WHERE job_run_id = ?
ORDER BY occurred_at
```

### Tasks agents can combine on their own

- **Morning digest:** tasks 1 + 2 + 9, written as a short message for the shop channel.
- **Maintenance shortlist:** tasks 4 + 6 + 10. Printers that fail often, drop
  offline or run off temperature come first.
- **Capacity planning:** tasks 8 + 12. Hours available versus expected job lengths.

Scheduled runs work well for these, for example a daily `grok`, `gemini` or
`claude` command-line run with a fixed prompt.

## What agents cannot do

This is intentional (CONSTRAINTS.md). Expect a refusal or an empty result for:

- Starting, pausing, resuming or cancelling prints, or changing temperatures,
  speeds or lights. The connector makes no MQTT publishes at all.
- Reading printer IP addresses, serial numbers or access codes.
- Camera feeds, snapshots, or enabling/disabling cameras (the MCP connector has no camera tools and cannot run host CLI commands).
- Writing, deleting or exporting from the database. `INSERT`, `UPDATE`,
  `DELETE`, `ATTACH`, writable `PRAGMA` and extensions are all rejected.
- History from before the history feature was installed.

## Checking the examples

`tests/test_agent_task_queries.py` runs every SQL block in this file through
`query_history_database` against a seeded database. Run it after editing this
guide:

```
py -m pytest tests/test_agent_task_queries.py -q
```
