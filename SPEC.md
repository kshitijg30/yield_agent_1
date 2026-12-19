# Yield — shared build contract (read this first, every builder)

Product: Yield sits between AI agents and paid data APIs (first: Crustdata). It tells a human, per search:
who ran it (which agent, which run), what it cost, what came back, what the agent did next, and what value it produced.
Buyer: data providers like Crustdata (prove ROI to their customers, spot churn) and teams running agents.

Everything lives in `~/assistant/workspace/yield/`. Python 3.10 **stdlib only** (no pip; PyPI is unreachable). umask 077.
One process serves everything on `127.0.0.1:8840`. SQLite at `var/yield.db` (WAL). Never print secrets.

## Files / owners
- `server.py` — HTTP server, gateway, ledger, APIs, SSE, ask. (backend builder)
- `ledger.py` — SQLite schema + queries. (backend builder)
- `mcp_yield.py` — stdio MCP server agents use; calls the gateway over HTTP. (backend builder)
- `static/index.html`, `static/app.js`, `static/app.css` — the UI. (UI builder)
- `agents/` — demo agent fleet run with `claude -p`, `agents/run_fleet.sh`. (fleet builder)
- `deploy/` — systemd user units + tunnel + access code. (fleet builder)
- `research.md` — how the industry does agent identity + attribution. (research builder)

## Secrets
- Crustdata key: DISABLED by owner. Live mode only if `~/.config/orgcomputers/crustdata_keys.txt` exists (first line = key). Never touch the .disabled files.
- Yield agent keys: `var/agent_keys.json` (0600) `{ "yk_...": {"agent_id": "...", "credit_cap": 80} }`, created by `server.py --issue-key AGENT_ID --cap N` (prints the key once to stdout for the fleet script, which writes it into that agent's MCP config file under `agents/conf/`, mode 0600).
- UI login: access code in `var/access_code.txt` (0600), cookie session. `/healthz` and `/gw/*` (agent-key auth) skip the cookie.

## Agent identity (how we tie every call to an agent)
1. **Virtual key per agent** (`x-yield-key`) — identity is set at the edge, not self-reported. Unknown key → 401.
2. **Run + step** — headers `x-yield-run` (one per agent task/run, e.g. `run_<agent>_<ts>`), `x-yield-step` (free text: "find CNC shops UK"), and optional W3C `traceparent` / `x-yield-parent-query` to link a search to the earlier search it came from (handoffs between agents).
3. **Result fingerprints** — every entity returned gets a stable `lead_id` = sha1(lowercased email or profile_url or domain)[:12]. Outcomes later match by email/domain/profile_url even if the reporter doesn't know the query_id.
4. **Action events** — agents report what they did next via `POST /v1/events` (or MCP tool `yield_report_action`).

## Gateway mode: REPLAY by default (Crustdata is switched OFF by the owner)
The Crustdata key files are deliberately disabled (`~/.config/orgcomputers/crustdata*.disabled`). NEVER read, rename or restore them.
Mode is `live` only if `~/.config/orgcomputers/crustdata_keys.txt` exists (it doesn't); otherwise `replay`.
Replay = answer from REAL Crustdata responses recorded earlier today, in
`/home/azureuser/assistant/workspace/conversations/C0CNE086Q5U_1797660393.880459/out/lanes/*_raw.jsonl` and `.../out/*_raw.jsonl`
(one JSON per line: `{"company": <company obj>, "jobs": [...], "people": [<person profile>], "contacts": [<contact enrich match>]}`).
Build an in-memory index at startup (read-only; never modify those files): companies by country (company.locations.country, ISO3 or name) + searchable text (name, industry, description fields if present), people by current crustdata_company_id, contacts by `matched_on` profile url, jobs.
- company/search: apply `locations.country` "in" filter and headcount filters if present; rank by keyword overlap between `search.query` (if any) and company text; return `{"companies":[...]}` limited to `limit`.
- person/search: filter by `experience.employment_details.current.crustdata_company_id` "in" list (+ title "(.)" contains filters if given) → `{"profiles":[...]}`.
- person/contact/enrich: `professional_network_profile_urls` → list of recorded contact objects for those urls.
- job/search: title contains filters + country → `{"job_listings":[...]}`.
Credits are still estimated (what it WOULD have cost) and the query row stores `mode='replay'`. The UI shows a clear "Replay mode — recorded Crustdata data, no live calls" banner.

## Gateway (live Crustdata calls, only if re-enabled)
`POST /gw/crustdata/<path>` e.g. `/gw/crustdata/company/search`, `/gw/crustdata/person/search`, `/gw/crustdata/person/contact/enrich`, `/gw/crustdata/job/search`.
- Auth `x-yield-key`. Body forwarded verbatim to `https://api.crustdata.com/<path>` with `authorization: Bearer <key>`, `x-api-version: 2025-11-01`.
- Enforce: per-agent credit_cap (estimate), global floor: refuse when real balance (`GET https://api.crustdata.com/user/credits`, cache 60s) < 1000. Cross-process pacing like Crustdata's limits (5 rpm search, 15 rpm enrich) — queue/sleep, don't 429.
- Credit estimate: company/job search 0.03 per row returned, person search 0.25 per profile returned, contact enrich 1.0 per profile url sent.
- Store query row + extracted entities. Respond with Crustdata's JSON unchanged, plus header `x-yield-query-id: q_<10 hex>`.

## Ledger schema (SQLite)
- `agents(agent_id PK, display_name, owner, purpose, created_at)`
- `runs(run_id PK, agent_id, goal, started_at, ended_at, status)`  — status: running|done|failed
- `queries(query_id PK, agent_id, run_id, step, parent_query_id, endpoint, mode, request_json, status_code, result_count, credits_est, latency_ms, created_at)`  — mode: replay|live
- `entities(lead_id, query_id, kind, name, company, domain, email, profile_url, title, country, PRIMARY KEY(lead_id, query_id))` — kind: company|person|contact|job
- `events(event_id PK, ts, agent_id, run_id, query_id NULL, lead_id NULL, type, detail_json, simulated INT DEFAULT 0)`
  types: `exported`, `email_drafted`, `email_sent`, `bounced`, `replied`, `meeting_booked`, `deal_won`, `discarded`, `note`.
  `simulated=1` for any outcome that did not really happen (demo). UI must show a "simulated" tag on those.

## HTTP API (JSON)
- `GET /api/overview` → `{credits_balance, credits_spent_today, agents:[{agent_id,display_name,purpose,runs,queries,credits,leads,emails,replies,meetings,cost_per_meeting}], totals:{...}}`
- `GET /api/queries?agent=&run=&limit=200` → list with `{query_id, agent_id, run_id, step, endpoint, result_count, credits_est, created_at, leads, emails, actions:{type:count}, outcomes:{replied,meeting_booked,deal_won}, verdict, verdict_reason}`
  verdict rules (code, not LLM): no results → "Wasted"; results but 0 actions after 24h → "Unused"; actions but no outcomes → "In progress"; ≥1 reply → "Paid off"; meetings → "Paid off"; credits per reply > 50 → "Expensive".
- `GET /api/query/<id>` → query + request filters (human readable) + entities (≤200) + events timeline + parent/children queries.
- `GET /api/runs?agent=` and `GET /api/run/<id>` → run with its queries in order + events (the "flow").
- `GET /api/events/stream` → SSE; pushes `{"kind":"query"|"event"|"run", ...}` as they happen (live view).
- `POST /v1/events` (auth x-yield-key OR UI session) body `{run_id?, query_id?, lead_id?, email?, domain?, type, detail?, simulated?}` → resolves lead_id from email/domain via entities.
- `POST /v1/runs` (x-yield-key) `{goal}` → `{run_id}`; `POST /v1/runs/<id>/end` `{status}`.
- `POST /api/ask` (UI session) `{question}` → `{answer, used:[query_ids]}`. Implementation: build a compact JSON digest of the ledger (overview + last 100 queries with verdicts + outcomes), run `claude -p --model sonnet --tools "" --setting-sources "" --strict-mcp-config --disable-slash-commands --no-session-persistence` with env stripped of ANTHROPIC_API_KEY/ANTHROPIC_AUTH_TOKEN/ANTHROPIC_BASE_URL and any CLAUDE_CODE_USE_BEDROCK/VERTEX vars; prompt says answer only from the digest, cite query ids, say "not in the ledger" when unknown. Timeout 90s, max 2 concurrent, cache identical question 60s.
- `GET /healthz` → `ok`.

## MCP server `mcp_yield.py` (stdio JSON-RPC 2.0, protocol "2025-06-18"; hand-rolled, no SDK)
Config via env: `YIELD_URL` (default http://127.0.0.1:8840), `YIELD_KEY`, `YIELD_RUN` (optional).
Tools: `crustdata_company_search(filters, search?, limit≤25)`, `crustdata_person_search(filters, limit≤25)`, `crustdata_contact_enrich(profile_urls≤10)`, `crustdata_job_search(filters, limit≤25)`, `yield_report_action(type, email?, domain?, query_id?, detail?)`, `yield_start_run(goal)`.
Each search tool takes an optional `step` (why) and `parent_query_id`; returns a trimmed result (names, titles, domains, emails, lead_id) + the query_id so the agent can cite it.

## UI (served at `/`)
Plain language for a non-technical human. Tabs: **Live** (what each agent is doing now — swimlane per agent, newest search on top, auto-updating via SSE), **Searches** (table + verdict, click → detail: who/why/filters in words/results/what happened next/value), **Agents** (per-agent cost, leads, outcomes, cost per meeting), **Ask** (question box → claude answer with links to query ids), **Connect an agent** (MCP config + REST snippet + outcome webhook, copy buttons), **How it works** (architecture SVG + identity explanation).
Design: Manrope; white ground, ink #101418, warm yellow #ffd84a only behind the single key figure, slate #475569; dark: #101418 ground. Must work at 400px wide.

## ADDED: Goals + intent (why was this search made?)
Core idea: Yield understands WHY each search was made and tracks it against the goal it serves.
- New table `goals(goal_id PK 'g_<8hex>', title, success_metric, target INT, owner, status open|met|dropped, created_at)`.
  e.g. title "Book meetings with UK CNC shop owners", success_metric "meeting_booked", target 5.
- `runs` gets `goal_id NULL`. `queries` gets `goal_id NULL, intent TEXT, intent_source TEXT ('declared'|'inferred'|'human'), intent_confidence REAL`.
- Goal resolution order per query: x-yield-goal header / MCP `goal_id` arg → the run's goal → none.
- Intent: if the agent passes `x-yield-step` / `step`, that is the declared intent. ALWAYS also run an async inference worker
  (background thread, `claude -p --model haiku` with the same flags/env stripping as /api/ask, max 2 concurrent, batch up to 10 queries per call)
  that reads the request filters + step + the run's earlier steps and writes a one-sentence plain-English intent
  ("Find owners of small UK CNC shops to pitch automated quoting") + confidence, and, when the query has no goal, a `suggested_goal_id`
  (best matching open goal) or `suggested_goal_title` (new). Store on the query. Never blocks the gateway.
- Goal progress is computed in code: counts of the goal's success_metric events on leads from its queries, vs target; plus credits spent, searches, leads.
- **No-goal searches**: any query with goal_id NULL appears in an "Unassigned" inbox in the UI with its inferred intent and suggested goal,
  and buttons: "Assign to <suggested goal>", "Create goal from this", "Mark as exploration". Assigning sets goal_id and intent_source='human'.
- API: `GET /api/goals` (with progress), `POST /api/goals` {title, success_metric, target}, `GET /api/goal/<id>` (runs, queries, progress over time),
  `GET /api/unassigned` (queries without goal, newest first, with inferred intent + suggestion),
  `POST /api/query/<id>/assign` {goal_id | new_goal:{title,success_metric,target} | exploration:true}.
  `/v1/runs` accepts `{goal, goal_id?}`; MCP `yield_start_run(goal, goal_id?)` and new MCP tool `yield_list_goals()` so agents can attach to existing goals.
- UI: new top-level **Goals** view (default landing page): each goal card = title, progress bar toward target (e.g. "2 of 5 meetings"), credits spent, cost per outcome so far,
  agents working on it, latest searches with their intent. Plus an **Unassigned searches** inbox with a count badge in the nav.
  Every search card/detail shows "Why: <intent>" with a small tag declared / inferred by Yield / set by a person.
- Fleet: create 2 goals before running agents; sdr-cnc + handoff-closer attach to goal 1, buyer-research to goal 2; market-mapper runs WITHOUT a goal
  (no yield_start_run goal) so its searches land in the Unassigned inbox with inferred intent.

## Deviations
- Verdicts: only the SPEC set is used. Blocked/failed requests (e.g. 402 credit cap) are stored with status_code>=400 and show as "Wasted"; results younger than 24h with no actions show "In progress" (not "Unused").
- credits_balance is notional (10000 minus estimated spend) in replay mode; /api/overview adds `mode` and `credits_balance_note`.
- Credit cap is checked up front against the worst case (limit x rate), so an agent near its cap is refused early (HTTP 402 `credit_cap_exceeded`; the blocked query is still logged).
- Exploration: POST /api/query/<id>/assign {exploration:true} sets goal_id='exploration' (pseudo goal, not in goals table), so it leaves the Unassigned inbox.
- queries has extra columns: inferred_intent, suggested_goal_id, suggested_goal_title, infer_state, infer_tries, trace_json. Declared step stays `intent` (source 'declared'); the haiku worker still writes inferred_intent + suggestion. If haiku fails twice, a heuristic intent is stored (confidence 0.2).
- Response shapes follow the coordinator's later message: /api/goals items carry progress{done,target,...}, credits, cost_per_outcome, agents, latest_queries; /api/goal/<id> = {goal, queries, runs} (+ goal fields spread); /api/unassigned = {queries:[...]}; query rows include parsed `request`; /api/mode includes `banner`.
- GET/POST /api/goals also accept x-yield-key (MCP yield_list_goals uses it). Events: client `event_id` is the idempotency key (same id again returns duplicate:true); `match_method` recorded. OTel headers: traceparent, baggage, gen_ai.agent.id / gen_ai.conversation.id (also x-gen-ai-* and baggage entries) stored in queries.trace_json; conversation id becomes the run id if no x-yield-run; MCP forwards params._meta.
- Env overrides YIELD_PORT / YIELD_VAR exist only so tests run an isolated instance.

## REDESIGN v2 (owner feedback: "doesn't make sense") — supersedes earlier UI sections where they conflict
Problems: (1) no answer on screen, 9 tabs; (2) value doesn't roll up — a company search shows 0 even though its child searches booked meetings;
(3) thin fake-looking demo, jargon (ids, "stated by agent"), notional "credits left".

### Backend v2
- **Chains**: every query gets `root_query_id` (follow parent_query_id up; a query with no parent is its own root). Actions/outcomes on ANY query
  in a chain (or on its leads) roll up to the chain. `GET /api/chains?goal=<id|none>` → list of
  `{root_query_id, title (plain sentence of what the chain was for), goal_id, agents:[display names], steps:[{query_id, agent, what (plain words), found, credits}],
    credits, found:{companies, people, emails}, used (count of actions: exported/email_drafted/email_sent), replies, meetings, simulated_outcomes:bool,
    verdict ('Paid off'|'Produced leads'|'Not used yet'|'Wasted'), verdict_reason (one sentence), cost_per_email, cost_per_meeting, started_at}`.
  Verdict in code: meetings or replies → Paid off; emails found but nothing used yet → Produced leads; results but no emails & no actions → Not used yet; 0 results or refused → Wasted.
  `GET /api/chain/<root_query_id>` → chain + steps with entities (≤50 per step) + events timeline.
- **Summary**: `GET /api/summary` → `{headline: one plain sentence computed in code, credits_spent, searches, chains, emails_found, used, replies, meetings,
   wasted_credits, unassigned_count, best:[top 5 chains by cost_per_email with ≥5 emails], worst:[5 chains with most credits and fewest emails],
   by_goal:[{goal_id,title,credits,emails,used,replies,meetings,target,metric,done}]}`.
- Remove the notional balance. `/api/mode` keeps replay info. No "credits left" anywhere unless live.
- **Import today's REAL lead-gen run** (read-only source, never modify): `scripts/import_history.py` reads
  `/home/azureuser/assistant/workspace/conversations/C0CNE086Q5U_1797660393.880459/out/lanes/*_raw.jsonl` (skip jobhunt/startups/avoca/test) and the run logs
  `parallel.log`, `parallel2.log`, `buyers.log` in that folder (lines like `[03_cnc_GBR] 60 rows, 28 with a named work email -> ... credits est 119`).
  Register agent `leadgen-pipeline` ("Lead-gen pipeline", purpose "Bulk lead searches run on Dec 19") and two goals:
  "Find named decision-maker emails for OrgComputers outreach" (metric email_found) and "Find physical-data buyers" (lanes starting 300_; metric email_found).
  For each lane: a chain of up to 3 queries with real timestamps spread over 06:50–08:20 UTC today: company search (or job search for 300_hiringdata_ALL) → person search (parent) → contact enrich (parent),
  credits from the log split proportionally (company 0.03/row, person 25 per 25 companies, enrich 1 per profile — scale so the sum equals the logged estimate),
  entities from the raw records (companies, people, contacts with best non-generic email), mode='replay', intent = plain sentence from the lane name
  (e.g. "Find owners of CNC machining shops in the UK"), intent_source 'declared'. Event `email_found` (real, simulated=0) per contact with an email.
  Idempotent (skip lanes already imported). These are REAL numbers — no simulated outcomes on them.
- Keep the 4-agent demo fleet data too (its simulated outcomes stay labelled).

### UI v2
- Nav: **Overview** (default), **Goals**, **Needs a goal (n)**, **Ask**, **Connect** (fold "How it works" into the bottom of Connect). Drop Live/Searches/Flows/Agents as tabs:
  a small "Live" dot in the header opens a drawer of the latest 20 searches.
- **Overview**: headline sentence (from /api/summary) as the page title; 4 big numbers (credits spent · named emails found · emails used by agents · meetings);
  "Where the credits went" — horizontal bars per goal (credits) with emails/meetings beside; "Best value searches" and "Least value searches" lists
  (plain title, agent, credits, emails, cost per email) — clicking opens the chain; a "Needs a goal" callout if any.
- **Chain page** (#chain-<root>): title sentence; one horizontal step row (search → search → actions → outcome) with what each step found and cost;
  a verdict box ("Paid off — 2 meetings, 8 credits, 4 credits per meeting"); the people/emails found (collapsible); timeline. This replaces Searches+Flows detail.
- **Goal page**: funnel bars Spent → Found → Used → Replied → Meetings; chains list sorted by value.
- Language: no ids visible (except a tiny "Copy ID" in chain detail), credits rounded to whole numbers (≥1) or 1 decimal, "Why" shown only as the chain title;
  only show a tag when Yield guessed ("Yield's guess"). Simulated outcomes keep a small "simulated" tag.
- v2: `queries.root_query_id` added (+ `query_refs` table); `email_found` added to event types; query rows' `actions`/`outcomes`/verdict are now chain roll-ups (own events in `own_actions`). Summary headline counts only non-simulated meetings/replies as real. Imported history: goal targets (500 / 200) are my placeholders; credits for lanes whose emails were added later by enrich_fix.py include +1 credit per profile (never logged); import is a replay-mode, real-data import with no simulated outcomes. `credits_balance` removed from /api/overview.

## V3: JOBS + CHECKPOINTS + VALUE THAT MATURES OVER TIME (supersedes "goals" in the UI; owner approved 2026-12-19)
Why: customers of Crustdata/Exa don't buy searches, they buy progress on a job (sales pipeline, hire, deal sourced, cited answer). Outcomes arrive days/weeks later. The product must (a) let the customer's agent or our agent declare checkpoints for a job, (b) credit searches for checkpoints reached, (c) show value maturing over time, never call a search "wasted" while its window is still open, (d) learn which kinds of searches pay off, only once there is enough evidence. See research-outcomes.md / research-buyers.md.

### Concepts
- **Job** = the existing `goals` row (keep table; UI calls it "Job"). Add columns `task TEXT` (plain description), `locked_at REAL`, `template TEXT`.
- **Checkpoint** (new table `checkpoints`): checkpoint_id, goal_id, ord, name (plain words, e.g. "Reply received"), event_type (the event that proves it: email_found|exported|email_sent|replied|meeting_booked|deal_won|cited|answer_accepted|custom), trust ('verified' = proven by an outside system event via /v1/events from inbox/CRM/app; 'judged' = Yield checked evidence against recorded search results; 'self' = agent said so), window_days (how long after the search we wait before calling it missed), is_success (exactly one per job: the checkpoint that means "paid off"), weight.
  Locked when job created (locked_at); edits after lock create a new version (just reject edits in v3, return 409).
- **Checkpoint hit** (new table `checkpoint_hits`): hit_id, goal_id, checkpoint_id, lead_id, query_id (credited search), root_query_id, share (credit share 0..1), ts, trust, evidence TEXT, simulated INT.
  Credit rule: a hit on a lead is credited to the chain(s) whose queries first returned that lead (entities table); if several chains returned it, share = 1/n each. Hits with trust 'self' are shown but NEVER counted in paid-off/credit-per-success numbers.
  Hits are derived from events: run a `recompute_hits()` after imports/events (idempotent).
- **Maturity** of a chain for a job: window_closes_at = chain started_at + success checkpoint window_days.
  Chain verdict v3: 'Paid off' (≥1 counted success hit) | 'On track' (an earlier checkpoint hit, window still open) | 'Maturing' (nothing yet, window open; show days left) | "Didn't pay off" (window closed, no success) | 'Wasted' (0 results returned). Replaces old verdicts.
- **Default templates** (used by draft fallback and import): 
  outbound-sales: Named email found (judged, 1d) → Added to outreach list (verified, 3d) → Email sent (verified, 7d) → Reply received (verified, 14d) → Meeting booked (verified, 30d, success).
  recruiting: Candidate profile found (judged,1d) → Contacted (verified,7d) → Replied (verified,14d) → Interview (verified,30d) → Hired (verified,90d, success).
  ai-answer (Exa-style RAG): Result returned (judged,0d) → Result cited in answer (judged,0d) → Answer accepted by user (verified,1d, success).
  deal-sourcing (VC): Company found (judged,1d) → Added to pipeline (verified,7d) → First call (verified,30d) → Term sheet / invest (verified,120d, success).
- **Agent-drafted checkpoints**: POST /api/jobs/draft {task} → `claude -p --model haiku` (subscription only, strip ANTHROPIC_API_KEY/AUTH_TOKEN/BASE_URL/BEDROCK/VERTEX env, 60s timeout) returns {title, template, checkpoints[...] } as JSON; on failure fall back to keyword match on templates. Human edits, then POST /api/jobs {title, task, checkpoints[]} locks it.
  MCP tools added to mcp_yield.py: `yield_start_job(task, checkpoints?)` → drafts+locks, returns job_id + checkpoints; `yield_checkpoint(job_id, checkpoint, email|lead_id|query_id, evidence)` → trust 'judged' if evidence string is found in a recorded entity/result of a credited query, else 'self'.
  REST: POST /v1/checkpoint same body with x-yield-key.

### Simulated history (demo only, always labelled)
Real searches are all from Dec 18–19 2026, so on their own they are all "Maturing". To show how value matures, add `scripts/simulate_history.py`: creates 8 weeks of backdated searches by re-using recorded results (replay), column `queries.simulated=1` (add column; also on runs/events/hits), across 3 jobs (outbound-sales for CNC/manufacturing, physical-data buyers outbound, plus an ai-answer job of ~40 small searches/week), with checkpoint events arriving over realistic lags (replies days 1–10, meetings days 3–25), conversion varying by country/industry (US/UK better than DE/IN like the real email data) and IMPROVING after week 4 because "agents started following Yield's learnings" (more budget to winners) — so the trend line visibly improves. Seeded RNG, idempotent (delete previous simulated rows first). Never touches real rows. All timestamps relative to now.
Every API accepts `?history=0` to exclude simulated rows (default includes them); every payload has `simulated_share` and items carry `simulated`.

### New / changed API
- GET /api/jobs → [{goal_id, title, task, template, locked_at, credits, searches, checkpoints:[{checkpoint_id,name,trust,window_days,is_success,reached,waiting,missed}], success:{reached, target}, credits_per_success (only counted hits), maturing_credits (credits of chains whose window is open), simulated}]
- GET /api/job/<id> → job + `cohorts`: [{week_start (ISO date), searches, credits, days_observed, curve:[{day, pct_reached_success, pct_reached_first_reply_or_2nd_last}], final_pct or null if still maturing}] + `chains` (v3 chain objects).
- POST /api/jobs/draft, POST /api/jobs (create+lock), GET /api/templates.
- GET /api/trend → weeks:[{week_start, credits, searches, successes, credits_per_success, mature: bool, pct_mature, projected_successes (only when !mature: successes so far + expected from mature cohorts' curves at same age; label as projection)}], plus `learning_applied_week`.
- GET /api/learned → segments:[{dimension: 'country'|'industry'|'agent'|'search pattern', value, searches_matured, successes, success_rate, credits_per_success, ci_low, ci_high (Wilson 80%), status: 'learning' (<8 matured searches or <3 successes) | 'confident', recommendation (plain sentence, only when confident, e.g. "Shift budget from Germany to US: 3.1× more meetings per credit")}], plus exploration_share (fraction of searches flagged explore — mark ~5% of simulated searches with trace explore=1) and a one-paragraph `how_it_learns`.
- Chains (/api/chains, /api/chain/<id>) gain: job_id, verdict (v3 set), maturity {status, window_closes_at, days_left}, checkpoints:[{checkpoint_id,name,trust,reached,first_hit_ts,day_reached (days after search) ,waiting,missed}], simulated.
- /api/summary headline rewritten: separates matured vs maturing ("Of 5,826 credits, 4,100 are on searches still inside their waiting window; on matured searches, a meeting cost ~X credits").
- /api/unassigned stays (searches without a job), assign body accepts {goal_id} | {new_goal:{title,task,template}} | {exploration:true}.
- Real imported OrgComputers lanes: attach to an outbound-sales job (template) — they show as Maturing with their real email_found hits as checkpoint 1.

### UI v3 (light YC theme already in static/app.css; keep index.html shell, nav: Overview, Searches, Jobs, Learned, Needs a job, Agents, Ask, Connect)
- Overview: KPIs (credits spent; successes so far [counted only]; credits per success on MATURED searches; credits still maturing). Main chart "Value over time": weekly bars = credits, line = credits per success; immature weeks drawn hatched/lighter with a "still maturing" label and a dashed projected point; vertical marker "agents started using Yield's learnings". Second chart: checkpoint funnel across jobs (counts per checkpoint, trust badge). Third: top 3 confident learnings + count still learning. Banner when simulated history included: "Weeks before Dec 18 are simulated to show how results mature. Real searches: Dec 18–19." with a toggle (history=0).
- Searches: table with Job, maturity pill ("Maturing · 11 days left"), checkpoint progress dots (filled = reached, ring = waiting, grey = missed), credits, verdict.
- Search detail: checkpoint timeline (vertical): each checkpoint with trust badge, reached on day N (count) / waiting until date / missed; people table (masked emails) ; steps flow.
- Jobs: cards with checkpoint chain chips + success progress + credits per success. "New job": textarea task → "Let the agent draft checkpoints" → editable list (name, proof/trust, wait days, success radio) → Lock. Job detail: cohort curve chart (x = days since search, y = % of searches that reached success; one line per weekly cohort, newer cohorts shorter lines since they're still maturing), checkpoint funnel, chains table.
- Learned: segment table with evidence bar + interval, status pill Learning/Confident, recommendation; explains exploration (≈5% of searches deliberately tried differently so Yield can compare fairly).
- Connect: add checkpoint MCP tools + /v1/checkpoint curl + trust levels explanation.
- Plain words everywhere, no ids except small footer; emails masked; simulated tags.
- **Owner clarification (2026-12-19):** jobs + checkpoints are generated at runtime by the agent from whatever task the user describes (any count, custom names/event slugs, per-checkpoint `proof` sentence, trust, window, one success); templates are only fallback + few-shot examples. Searches attach at runtime via `x-yield-job` header / MCP job_id; custom checkpoints are tracked via /v1/events and /v1/checkpoint. Store `drafted_by` ('agent'|'template'|'human-edited').

### V3 backend: deviations (2026-12-19)
- Jobs/checkpoints are GENERATED AT RUNTIME (owner clarification): POST /api/jobs/draft calls claude -p haiku with the task and returns 3-7 task-specific checkpoints (free-form names, any snake_case `event_type` slug, trust, `proof` sentence, window_days, exactly one is_success; clamped by `ledger.normalize_checkpoints`). The four templates are only the fallback (keyword match) and few-shot examples. `goals.drafted_by` ('agent'|'template'|'human-edited') and `checkpoints.proof` are exposed in /api/jobs.
- Custom checkpoints work end to end: /v1/events accepts any slug; /v1/checkpoint credits the checkpoint with that event_type; `results_returned` is a derived type (hit created from a search that returned rows), never posted. New fixed types cited, answer_accepted, custom were added.
- Searches attach to a job with header `x-yield-job` (x-yield-goal kept); MCP yield_start_job stores the job and later search calls carry it; search tools take job_id. New POST /v1/jobs (key auth) = draft + lock in one call.
- Trust: events carry `events.trust`. UI session or a key issued with `server.py --issue-key X --verifier` = verified; other agent keys = self; evidence found in recorded results (via /v1/checkpoint) = judged. A hit counts only if trust is not 'self' AND at least the checkpoint's required trust (`checkpoint_hits.counted`). Imported email_found = judged; old simulated fleet events = verified; real agent-reported events = self.
- Hit credit: an event on a lead is credited to chains of the same job that returned the lead at or before the event time (share 1/n); lead-less events credit the event's own chain. Full rebuild: `ledger.recompute_hits()`; incremental on every event/search.
- Verdicts: 'On track' means a counted hit on a checkpoint after the first. Chains without a job get verdict 'No job' (extra value to the SPEC set). /api/queries keeps the legacy per-search verdicts; /api/chains + /api/chain use v3.
- Legacy goals were migrated to locked jobs on the outbound-sales template (success_metric -> meeting_booked, target capped at 10 since the old targets were placeholders). The fleet's old simulated replies/meetings on real leads now credit real chains too (flagged simulated; gone with ?history=0).
- Simulated history: 12 weeks (not 8) so that, with the improvement starting in week 5, several improved weeks are already mature; jobs were drafted by claude (recorded in scripts/recorded_drafts.json, reused on re-runs unless --redraft); simulated jobs/agents/runs/queries/events/hits carry simulated=1 (added columns on goals, agents, runs, queries; events/hits already). Lead ids, domains and emails of simulated entities are synthetic (*.example) so they never match real leads.
- ?history=0 is a per-request switch (thread-local) honoured by jobs, chains, summary, trend, learned, queries, overview, goals. Array endpoints (/api/jobs, /api/chains) cannot carry a top-level simulated_share: it is the header x-yield-simulated-share, items carry `simulated`; /api/chains defaults to limit=300 (header x-yield-total).
- Learned segments are computed per job (each segment has job_id/job_title); 'successes' in segments are matured chains that reached success (binary, weighted by credit share), used for the Wilson 80% interval.
- Trend: weeks are ISO weeks of the chain start; successes are cohort-based; projection = ratio of the cohort's progress to mature cohorts' curves (falls back to the mature average when too early). `learning_applied_week` comes from meta table key learning_applied_ts.

> Naming: the product is now called **Payoff** (was Yield) in all user-visible text. Backend accepts both `x-payoff-*` and `x-yield-*` headers, both `PAYOFF_*` and `YIELD_*` env vars, and `payoff_*` aliases of the `yield_*` MCP tools. Folder, systemd units, DB file and Python modules keep the old name.
