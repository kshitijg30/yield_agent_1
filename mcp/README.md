# Payoff MCP server

`mcp/payoff_mcp.py` is a stdio MCP server named `payoff` (stdlib only, Python 3.10). It talks to the Payoff gateway
and attaches every search to a job, so Payoff can show which searches paid off.

Env: `PAYOFF_URL` (default http://127.0.0.1:8840) and `PAYOFF_KEY` (an agent key; `YIELD_URL`/`YIELD_KEY` also work).
Issue a key: `python3 server.py --issue-key my-agent --cap 60 --name "My agent"` (the key is printed once).

Tools: `payoff_start_job(task)`, `payoff_search_companies`, `payoff_search_people`, `payoff_find_emails`,
`payoff_checkpoint(job_id, checkpoint, email|lead_id|query_id, evidence)`, `payoff_job_status(job_id)`.

Claude Code (`.mcp.json` or `claude mcp add-json payoff '<json>'`), Claude Desktop (`claude_desktop_config.json`) and Cursor (`~/.cursor/mcp.json`) all use:

```json
{"mcpServers": {"payoff": {"command": "python3",
  "args": ["/home/azureuser/assistant/workspace/yield/mcp/payoff_mcp.py"],
  "env": {"PAYOFF_URL": "http://127.0.0.1:8840", "PAYOFF_KEY": "yk_..."}}}}
```

Raw check: `printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | PAYOFF_KEY=yk_... python3 mcp/payoff_mcp.py`

The older `mcp_yield.py` (yield_* tool names) still works unchanged.

## Agent loop (all tools are for agents; the UI only watches)

1. `payoff_start_job(task)` - Payoff drafts and locks checkpoints.
2. `payoff_advise(job_id, planned)` - before searching: what paid off on similar jobs, what to avoid, `explore` flag (~5%). Needs the server patch (`agents/live/server_patch.py.txt`) so agent keys can read `/api/learned`; until then it answers "unavailable".
3. `payoff_search_companies` -> `payoff_search_people` -> `payoff_find_emails` (pass `from_query_id`, a `step` sentence).
4. `payoff_checkpoint(job_id, checkpoint, lead_id, evidence)` - evidence must be one exact value from the lead's row to count as "judged".
5. `payoff_report_outcome` - only for outcomes seen in an outside system (reply, meeting).
6. `payoff_job_status` and `payoff_my_performance(period_days?, job_id?)` - own funnel, credits per success (matured only), trend, vs other agents, do more/do less. Full version needs `GET /v1/my/performance` from the patch; until then it returns this session's job only.
