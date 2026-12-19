# Payoff

Payoff is a gateway, ledger and dashboard that tells a data-API customer (built against Crustdata) which of their AI agents' searches actually paid off.

An agent opens a job from any task. Payoff drafts checkpoints for that job at runtime and locks them before any search runs. Every search then goes through Payoff and is tied to the job and its leads. Outcomes such as replies and booked calls come in later and are credited back to the searches behind them. Each checkpoint carries a trust level (verified, judged or self-reported), and self-reported steps are never counted. Value is allowed to mature over each checkpoint's window, and agents can ask Payoff what has paid off before they spend more.

The primary users are agents, through MCP. The web UI is for people to watch.

## Layout

- `server.py`: stdlib HTTP server and gateway (default `127.0.0.1:8840`). Runs in replay mode on recorded Crustdata results by default.
- `ledger.py`: SQLite ledger for jobs, checkpoints, hits, credit and maturity.
- `static/`: the dashboard (vanilla JS, no build step).
- `mcp/payoff_mcp.py`: stdio MCP server named `payoff`. Tools: `payoff_start_job`, `payoff_advise`, `payoff_search_companies`, `payoff_search_people`, `payoff_find_emails`, `payoff_checkpoint`, `payoff_report_outcome`, `payoff_job_status`, `payoff_my_performance`. See `mcp/README.md`.
- `mcp_yield.py`: the older `yield_*` MCP tools, still supported.
- `agents/live/`: a runner that starts a real Claude agent wired only to the Payoff MCP tools and streams its events to the UI.
- `agents/`: the fleet scripts, prompts and outcome simulator used to generate data.
- `scripts/simulate_history.py`: seeded, labelled 12-week simulated history used for the demo charts.
- `tests/test_backend.py`: backend tests (`python3 -m unittest tests.test_backend`).
- `deploy/`: systemd user units for the server and a Cloudflare quick tunnel.
- `SPEC.md`: the full design contract. `research*.md`: notes on outcome measurement and how data-API buyers judge value.
- `docs/deck/`: the demo deck's slide sources.

## Run

```
python3 server.py            # serves on 127.0.0.1:8840; access code is written to var/access_code.txt
python3 -m unittest tests.test_backend
```

To connect an agent, issue a key (`python3 server.py --issue-key <agent-id>`) and point an MCP client at `mcp/payoff_mcp.py` with `PAYOFF_URL` and `PAYOFF_KEY` set.

## Status

Simulated history is labelled in the product, and the real jobs are still inside their outcome windows. Searches replay recorded results rather than calling the live API. The `npx @payoff/mcp` install shown in the UI is a placeholder until the package is published.
