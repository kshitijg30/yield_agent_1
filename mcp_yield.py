#!/usr/bin/env python3
"""Payoff MCP server (stdio, newline-delimited JSON-RPC 2.0). Env: YIELD_URL, YIELD_KEY, YIELD_RUN, YIELD_GOAL. stdlib only."""
import json, os, sys, urllib.request, urllib.error
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ledger as L

URL = (os.environ.get("PAYOFF_URL") or os.environ.get("YIELD_URL") or "http://127.0.0.1:8840").rstrip("/")
KEY = (os.environ.get("PAYOFF_KEY") or os.environ.get("YIELD_KEY") or "")
STATE = {"run": (os.environ.get("PAYOFF_RUN") or os.environ.get("YIELD_RUN")) or None, "goal": (os.environ.get("PAYOFF_GOAL") or os.environ.get("YIELD_GOAL")) or None}
PROTO = "2025-06-18"

COMMON = {"step": {"type": "string", "description": "Why you are making this search, in one plain sentence."},
          "parent_query_id": {"type": "string", "description": "query_id of the earlier search this one follows from."},
          "goal_id": {"type": "string", "description": "Goal this search serves (see yield_list_goals)."},
          "job_id": {"type": "string", "description": "Job this search serves (from yield_start_job / yield_list_jobs). Defaults to the job you started."}}


def tool(name, desc, props, req=()):
    return {"name": name, "description": desc, "inputSchema": {"type": "object", "properties": props, "required": list(req)}}


LIM = {"type": "integer", "maximum": 25, "description": "max rows, 1-25"}
TOOLS = [
    tool("crustdata_company_search",
         "Find companies. Use `query` for what the company does (keywords like 'cnc machining') and `countries` for where (names or ISO3). "
         "Country is a hard filter. Returns trimmed rows + query_id (use it as from_query_id in person search).",
         dict({"query": {"type": "string", "description": "keywords describing the business"},
               "countries": {"type": "array", "items": {"type": "string"}, "description": "e.g. ['United Arab Emirates'] or ['ARE']"},
               "min_staff": {"type": "integer"}, "max_staff": {"type": "integer"}, "limit": LIM,
               "filters": {"type": "object", "description": "ADVANCED escape hatch: raw Crustdata filter JSON. Prefer the params above."}},
              **COMMON)),
    tool("crustdata_person_search",
         "Find people at companies. Give `from_query_id` (a company search you ran: people at THOSE companies) or `company_ids`; "
         "then `titles` (case-insensitive substrings like 'owner', 'founder') and optional `countries`, `industry`.",
         dict({"from_query_id": {"type": "string", "description": "query_id of a company search; restricts to its companies"},
               "company_ids": {"type": "array", "items": {"type": "integer"}},
               "titles": {"type": "array", "items": {"type": "string"}},
               "countries": {"type": "array", "items": {"type": "string"}},
               "industry": {"type": "string"}, "limit": LIM,
               "filters": {"type": "object", "description": "ADVANCED escape hatch: raw Crustdata filter JSON."}}, **COMMON)),
    tool("crustdata_contact_enrich",
         "Get business emails. Give `profile_urls` (<=10) or `from_query_id` (people returned by a person search). Costs 1 credit per profile.",
         dict({"profile_urls": {"type": "array", "items": {"type": "string"}, "maxItems": 10},
               "from_query_id": {"type": "string"}}, **COMMON)),
    tool("crustdata_job_search", "Find job listings by `titles` and `countries`.",
         dict({"titles": {"type": "array", "items": {"type": "string"}}, "countries": {"type": "array", "items": {"type": "string"}},
               "posted_after": {"type": "string", "description": "ISO date"}, "limit": LIM,
               "filters": {"type": "object", "description": "ADVANCED: raw Crustdata filter JSON."}}, **COMMON)),
    tool("yield_report_action", "Report what you did with a lead (so Payoff can show the value of the search).",
         {"type": {"type": "string", "description": "event type: " + ", ".join(L.EVENT_TYPES) + " or any snake_case slug used by a custom checkpoint"}, "email": {"type": "string"}, "domain": {"type": "string"},
          "query_id": {"type": "string"}, "event_id": {"type": "string", "description": "optional idempotency key"},
          "detail": {"type": "object"}}, ["type"]),
    tool("yield_start_run", "Start a new run (one task) optionally attached to an existing goal.",
         {"goal": {"type": "string", "description": "what this run is trying to do"}, "goal_id": {"type": "string"}}, ["goal"]),
    tool("yield_start_job", "Declare the job you are doing. Payoff drafts task-specific checkpoints (milestones that show progress, e.g. reply, "
         "meeting, pilot signed), locks them, and returns job_id plus the checkpoints. Later searches in this session are attached to the job "
         "automatically; pass job_id on a search to override.",
         {"task": {"type": "string", "description": "plain description of what you are trying to achieve"},
          "title": {"type": "string"}, "target": {"type": "integer", "description": "how many successes you are aiming for"},
          "checkpoints": {"type": "array", "description": "optional: your own checkpoints [{name, event_type, trust, proof, window_days, is_success}]",
                          "items": {"type": "object"}}}, ["task"]),
    tool("yield_checkpoint", "Report that a lead or search reached a checkpoint of your job. Give the evidence (a quote, a name, an address). "
         "Evidence found in the recorded search results counts as 'judged'; claims without it are 'self' and never counted toward the result.",
         {"job_id": {"type": "string"}, "checkpoint": {"type": "string", "description": "checkpoint name or id"},
          "email": {"type": "string"}, "domain": {"type": "string"}, "lead_id": {"type": "string"}, "query_id": {"type": "string"},
          "evidence": {"type": "string"}}, ["checkpoint"]),
    tool("yield_list_jobs", "List jobs and their checkpoints so you can attach your searches to one.", {}),
    tool("yield_list_goals", "List open goals so you can attach your run or searches to one.", {}),
]


def http(method, path, body=None, extra=None):
    h = {"content-type": "application/json", "x-payoff-key": KEY}
    h.update(extra or {})
    req = urllib.request.Request(URL + path, data=json.dumps(body).encode() if body is not None else None, headers=h, method=method)
    try:
        r = urllib.request.urlopen(req, timeout=120)
        return r.status, dict(r.headers), json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try:
            return e.code, dict(e.headers), json.loads(e.read())
        except Exception:
            return e.code, {}, {"error": "http_%d" % e.code}
    except Exception as e:
        return 0, {}, {"error": "cannot reach payoff: %s" % type(e).__name__}


def trim(endpoint, resp):
    items = []
    for e in L.extract_entities(endpoint, resp)[:25]:
        items.append({k: e[k] for k in ("name", "title", "company", "domain", "country", "email", "lead_id")} |
                     ({"profile_url": e["profile_url"]} if e["kind"] in ("person", "contact") else {}))
    return items


def _l(v):
    return [x for x in (v if isinstance(v, list) else [v]) if x not in (None, "")]


def _cond(field, typ, val):
    return {"field": field, "type": typ, "value": val}


def build_body(endpoint, a):
    """friendly params -> real Crustdata filter JSON (raw `filters` is an escape hatch, ANDed in)."""
    conds = []
    body = {}
    cc = _l(a.get("countries") or a.get("country"))
    if endpoint == "company/search":
        if cc:
            conds.append(_cond("locations.country", "in", [L.iso(c) for c in cc]))
        if a.get("min_staff") is not None:
            conds.append(_cond("headcount.total", "=>", a["min_staff"]))
        if a.get("max_staff") is not None:
            conds.append(_cond("headcount.total", "=<", a["max_staff"]))
        if a.get("query"):
            body["search"] = {"query": str(a["query"]), "mode": "semantic"}
    elif endpoint == "person/search":
        ids = [int(x) for x in _l(a.get("company_ids"))]
        if ids:
            conds.append(_cond("experience.employment_details.current.crustdata_company_id", "in", ids))
        ts = [str(t) for t in _l(a.get("titles"))]
        if ts:
            conds.append({"op": "or", "conditions": [_cond("experience.employment_details.current.title", "(.)", t) for t in ts]})
        if cc:
            conds.append(_cond("basic_profile.location.country", "in", [L.country_name(c) for c in cc]))
        if a.get("industry"):
            conds.append(_cond("experience.employment_details.current.company_industries", "(.)", str(a["industry"])))
        if a.get("from_query_id"):
            body["payoff_from_query_id"] = str(a["from_query_id"])
    elif endpoint == "job/search":
        ts = [str(t) for t in _l(a.get("titles"))]
        if ts:
            conds.append({"op": "or", "conditions": [_cond("job_details.title", "(.)", t) for t in ts]})
        if cc:
            conds.append(_cond("location.country", "in", [L.country_name(c) for c in cc]))
        if a.get("posted_after"):
            conds.append(_cond("metadata.date_added", "=>", str(a["posted_after"])))
    elif endpoint == "person/contact/enrich":
        body["professional_network_profile_urls"] = [str(u) for u in _l(a.get("profile_urls"))][:10]
        body["fields"] = ["contact.business_emails"]
        if a.get("from_query_id"):
            body["payoff_from_query_id"] = str(a["from_query_id"])
    if a.get("filters"):
        conds.append(a["filters"])
    if conds:
        body["filters"] = conds[0] if len(conds) == 1 else {"op": "and", "conditions": conds}
    return body


def search(endpoint, a, meta):
    body = build_body(endpoint, a)
    if a.get("from_query_id") and not a.get("parent_query_id"):
        a = dict(a, parent_query_id=a["from_query_id"])
    if endpoint == "person/contact/enrich":
        pass
    else:
        body["limit"] = max(1, min(int(a.get("limit") or 25), 25))
    h = {}
    if a.get("step"):
        h["x-payoff-step"] = str(a["step"])
    if a.get("parent_query_id"):
        h["x-payoff-parent-query"] = a["parent_query_id"]
    if STATE["run"]:
        h["x-payoff-run"] = STATE["run"]
    g = a.get("job_id") or a.get("goal_id") or STATE["goal"]
    if g:
        h["x-payoff-job"] = g
    for k in ("traceparent", "baggage"):
        if meta.get(k):
            h[k] = str(meta[k])
    for k, hk in (("gen_ai.agent.id", "x-gen-ai-agent-id"), ("gen_ai.conversation.id", "x-gen-ai-conversation-id")):
        if meta.get(k):
            h[hk] = str(meta[k])
    st, hdr, resp = http("POST", "/gw/crustdata/" + endpoint, body, h)
    hl = {k.lower(): v for k, v in hdr.items()}
    if st != 200:
        return {"error": resp.get("error", "failed") if isinstance(resp, dict) else "failed", "http_status": st,
                "query_id": hl.get("x-yield-query-id")}, True
    return {"query_id": hl.get("x-yield-query-id"), "credits_est": float(hl.get("x-yield-credits-est") or 0),
            "count": len(trim(endpoint, resp)), "results": trim(endpoint, resp)}, False


def call(name, a, meta):
    if name.startswith("payoff_"):
        name = "yield_" + name[7:]  # payoff_* aliases of the yield_* tools
    if name == "crustdata_company_search":
        return search("company/search", a, meta)
    if name == "crustdata_person_search":
        return search("person/search", a, meta)
    if name == "crustdata_contact_enrich":
        return search("person/contact/enrich", a, meta)
    if name == "crustdata_job_search":
        return search("job/search", a, meta)
    if name == "yield_report_action":
        body = {k: a[k] for k in ("type", "email", "domain", "query_id", "detail", "event_id") if a.get(k) is not None}
        if STATE["run"]:
            body["run_id"] = STATE["run"]
        st, _, r = http("POST", "/v1/events", body)
        return r, st != 200
    if name == "yield_start_run":
        body = {"goal": a.get("goal", "")}
        g = a.get("goal_id") or STATE["goal"]
        if g:
            body["goal_id"] = g
        st, _, r = http("POST", "/v1/runs", body)
        if st == 200:
            STATE["run"] = r["run_id"]
            if r.get("goal_id"):
                STATE["goal"] = r["goal_id"]
        return r, st != 200
    if name == "yield_start_job":
        body = {k: a[k] for k in ("task", "title", "target", "checkpoints") if a.get(k)}
        st, _, r = http("POST", "/v1/jobs", body)
        if st != 200:
            return r, True
        STATE["goal"] = r["job_id"]
        return {"job_id": r["job_id"], "title": r["title"], "drafted_by": r["drafted_by"],
                "checkpoints": [{k: c[k] for k in ("checkpoint_id", "name", "event_type", "trust", "proof", "window_days", "is_success")}
                                for c in r["checkpoints"]]}, False
    if name == "yield_checkpoint":
        body = {k: a[k] for k in ("checkpoint", "email", "domain", "lead_id", "query_id", "evidence") if a.get(k)}
        body["job_id"] = a.get("job_id") or STATE["goal"]
        if STATE["run"]:
            body["run_id"] = STATE["run"]
        st, _, r = http("POST", "/v1/checkpoint", body)
        if st == 200:
            r = {k: r[k] for k in ("checkpoint", "trust", "counted", "credited")} | {"success": r["job"]["success"]}
        return r, st != 200
    if name == "yield_list_jobs":
        st, _, r = http("GET", "/api/jobs")
        if st != 200:
            return r, True
        return {"jobs": [{"job_id": j["job_id"], "title": j["title"], "task": j["task"], "success": j["success"],
                          "checkpoints": [c["name"] for c in j["checkpoints"]]} for j in r if j["status"] == "open"]}, False
    if name == "yield_list_goals":
        st, _, r = http("GET", "/api/goals")
        if st != 200:
            return r, True
        return {"goals": [{"goal_id": g["goal_id"], "title": g["title"], "success_metric": g["success_metric"],
                           "target": g["target"], "outcomes_so_far": g["progress"]["outcomes"], "status": g["status"]}
                          for g in r if g["status"] == "open"]}, False
    return {"error": "unknown tool"}, True


def handle(m):
    mid, meth, p = m.get("id"), m.get("method"), m.get("params") or {}
    if meth == "initialize":
        return {"protocolVersion": PROTO, "capabilities": {"tools": {}}, "serverInfo": {"name": "payoff", "version": "1.0"}}
    if meth == "ping":
        return {}
    if meth == "tools/list":
        return {"tools": TOOLS + [dict(t, name="payoff_" + t["name"][6:]) for t in TOOLS if t["name"].startswith("yield_")]}
    if meth == "tools/call":
        try:
            res, err = call(p.get("name"), p.get("arguments") or {}, p.get("_meta") or {})
        except Exception as e:
            res, err = {"error": "%s: %s" % (type(e).__name__, e)}, True
        return {"content": [{"type": "text", "text": json.dumps(res, separators=(",", ":"))}], "isError": err}
    if mid is None:
        return None  # notification (notifications/initialized etc.)
    raise KeyError(meth)


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            m = json.loads(line)
        except ValueError:
            continue
        mid = m.get("id")
        try:
            r = handle(m)
        except KeyError:
            out = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}}
        except Exception as e:
            out = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e)}}
        else:
            if mid is None:
                continue
            out = {"jsonrpc": "2.0", "id": mid, "result": r}
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
