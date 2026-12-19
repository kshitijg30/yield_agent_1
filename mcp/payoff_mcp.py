#!/usr/bin/env python3
"""Payoff MCP server ("payoff"), stdio. Env: PAYOFF_URL, PAYOFF_KEY (fallback YIELD_URL/YIELD_KEY).
Agent-facing layer over ../mcp_yield.py. Advice reads /api/learned with the agent's own key; that needs the server
patch in agents/live/server_patch.py.txt (until then payoff_advise says advice is unavailable)."""
import json, os, random, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import mcp_yield as M

T = {t["name"]: t for t in M.TOOLS}
J = {"type": "string", "description": "job_id returned by payoff_start_job (optional after you started a job in this session)"}


def alias(new, old, desc):
    t = json.loads(json.dumps(T[old])); t["name"] = new; t["description"] = desc
    return t


SEARCH_NOTE = (" Pass job_id so Payoff can attribute the result. Always give `step`: one plain sentence on why. "
               "Returns query_id (pass it as from_query_id to the next stage), credits_est and trimmed rows with lead_id values you can cite in payoff_checkpoint.")
TOOLS = [
    alias("payoff_start_job", "yield_start_job",
          "CALL FIRST, once per task. Declares what you are trying to achieve; Payoff drafts 3-7 task-specific checkpoints (milestones such as 'Named email found', "
          "'Meeting booked'), locks them, and returns job_id + checkpoints. Inputs: task (plain sentence, required), optional title, target (successes wanted). "
          "Output: job_id, checkpoints[{name, event_type, trust, proof}]. Later searches attach to this job automatically."),
    M.tool("payoff_advise",
           "CALL BEFORE EACH NEW SEARCH PLAN (at least once, right after payoff_start_job). Asks Payoff what it has learned about jobs like yours from past searches whose outcomes have matured: "
           "which countries/industries/search patterns paid off, which to avoid, expected credits per success, and confidence. Inputs: job_id or task, and optionally `planned` "
           "(one sentence on the search you intend, e.g. 'UK CNC shops, then owners'). Output: headline (one sentence), do[], avoid[], expected_credits_per_success, "
           "confidence ('confident'|'learning'|'none'), explore (true ~5% of the time: then deliberately try a DIFFERENT country/industry/pattern than advised, so Payoff can compare fairly), "
           "planned_check (how your planned search compares). Follow the advice unless explore is true.",
           {"job_id": J, "task": {"type": "string", "description": "what you are about to do; used if no job_id or to find similar past jobs"},
            "planned": {"type": "string", "description": "your intended next search, in plain words"}}),
    alias("payoff_search_companies", "crustdata_company_search",
          "STAGE 1. Find companies. Inputs: `query` (what the business does, e.g. 'cnc machining'), `countries` (names or ISO3, hard filter), min_staff/max_staff, limit (<=25)." + SEARCH_NOTE),
    alias("payoff_search_people", "crustdata_person_search",
          "STAGE 2. Find people at companies. Inputs: `from_query_id` (the company search's query_id) and `titles` (substrings such as 'owner','founder','managing director'), optional countries/industry, limit (<=25)." + SEARCH_NOTE),
    alias("payoff_find_emails", "crustdata_contact_enrich",
          "STAGE 3. Get business emails, 1 credit per profile, so keep it to a few. Inputs: `from_query_id` (the person search's query_id) or `profile_urls` (<=10)." + SEARCH_NOTE),
    alias("payoff_checkpoint", "yield_checkpoint",
          "Report that a lead reached one of your job's checkpoints. Inputs: job_id, checkpoint (name or id), one of lead_id/email/query_id, and `evidence`. "
          "Evidence MUST be ONE exact value copied from the search results for that lead (e.g. the email address, the person's name, or the company name), not a paraphrase or a list; "
          "only then Payoff marks it 'judged' and counts it. Anything else is 'self' and never counted. Do not report outcomes that happen outside search (replies, meetings): use payoff_report_outcome for those. "
          "Output: trust, counted, credited, success (reached/target)."),
    M.tool("payoff_report_outcome",
           "Report an outcome that happened in an OUTSIDE system (reply received, meeting booked, deal won, bounce) for a lead. Only call when you actually observed it in that system; "
           "never infer it. Inputs: type ('replied'|'meeting_booked'|'deal_won'|'bounced'|'email_sent'|'exported' or a snake_case custom type), one of email/lead_id, evidence (the quote or reference), optional query_id. "
           "Output: event_id and which search chains were credited. Trust is 'verified' only if your key belongs to the outside system; otherwise it is shown but not counted.",
           {"type": {"type": "string"}, "email": {"type": "string"}, "lead_id": {"type": "string"}, "query_id": {"type": "string"}, "evidence": {"type": "string"},
            "job_id": J}, ["type"]),
    M.tool("payoff_my_performance",
           "CALL AT THE END OF A TASK (or when asked how you are doing). Measures YOUR OWN results, keyed by your key: your jobs with funnel per checkpoint, credits spent, "
           "credits per success (matured searches only; credits still inside their outcome window are reported as maturing, not counted against you), weekly trend vs your previous weeks, "
           "comparison with other agents on the same jobs, your best/worst search approaches, and 1-3 concrete do-more/do-less suggestions. Inputs: optional period_days (e.g. 7, 30) and optional job_id. "
           "Output: jobs[], credits_per_success_matured, maturing_credits, trend_weeks[], vs_other_agents, best_approaches[], worst_approaches[], suggestions[]. "
           "Early results are mostly 'maturing': say so honestly rather than claiming success or failure.",
           {"period_days": {"type": "integer"}, "job_id": J}),
    M.tool("payoff_job_status",
           "Check progress of your job. Inputs: job_id (optional). Output: funnel per checkpoint (reached, counted, still waiting for its window, missed), success reached/target, "
           "credits spent, credits still maturing, credits_per_success (matured only), searches. Call it before deciding to stop or spend more.",
           {"job_id": J}),
]
MAP = {"payoff_start_job": "yield_start_job", "payoff_search_companies": "crustdata_company_search",
       "payoff_search_people": "crustdata_person_search", "payoff_find_emails": "crustdata_contact_enrich",
       "payoff_checkpoint": "yield_checkpoint"}

STOP = {"the", "and", "for", "with", "find", "book", "owners", "shops", "buyers"}


def toks(s):
    return {w for w in re.findall(r"[a-z]{3,}", (s or "").lower()) if w not in STOP}


def advise(a):
    st, _, data = M.http("GET", "/api/learned")
    if st != 200:
        data = None
    explore = random.random() < float((data or {}).get("exploration_share") or 0.05)
    none = {"confidence": "none", "do": [], "avoid": [], "expected_credits_per_success": None, "explore": explore, "planned_check": None}
    if not data or not data.get("segments"):
        return dict(none, headline="Payoff advice is unavailable right now; pick a sensible search and report checkpoints.")
    task = a.get("task") or ""
    jid = a.get("job_id") or M.STATE["goal"]
    if jid and not task:
        st, _, jobs = M.http("GET", "/api/jobs")
        for j in (jobs if st == 200 and isinstance(jobs, list) else []):
            if j["job_id"] == jid:
                task = j["task"]
    byjob = {}
    for s in data["segments"]:
        byjob.setdefault(s["job_id"], []).append(s)
    ttoks = toks(task) | toks(a.get("planned"))

    def score(j):
        s0 = byjob[j][0]
        return len(ttoks & (toks(s0["job_title"]) | toks(s0.get("success_name")) | toks(" ".join(x["label"] for x in byjob[j]))))
    best = max(byjob, key=score) if ttoks else None
    if not best or score(best) == 0:
        return dict(none, headline="No similar past job in Payoff yet; run a sensible search.")
    ss = [s for s in byjob[best] if s["status"] == "confident" and s.get("credits_per_success")]
    do, avoid = [], []
    for dim in sorted({s["dimension"] for s in ss}):
        d = sorted((s for s in ss if s["dimension"] == dim), key=lambda s: s["credits_per_success"])
        if len(d) < 2:
            continue
        top, bot = d[0], d[-1]
        ratio = round(bot["credits_per_success"] / top["credits_per_success"], 1)
        if ratio < 1.3:
            continue
        do.append({"dimension": dim, "value": top["label"], "credits_per_success": top["credits_per_success"], "success_rate": top["success_rate"],
                   "matured_searches": top["searches_matured"], "why": "%s× cheaper per '%s' than %s" % (ratio, top["success_name"], bot["label"])})
        avoid.append({"dimension": dim, "value": bot["label"], "credits_per_success": bot["credits_per_success"], "success_rate": bot["success_rate"]})
    do.sort(key=lambda x: x["credits_per_success"])
    planned_check = None
    for s in ss:
        if a.get("planned") and toks(s["label"]) and toks(s["label"]) <= toks(a["planned"]):
            planned_check = "%s %s: %.0f credits per '%s' (%d matured searches)" % (s["dimension"], s["label"], s["credits_per_success"], s["success_name"], s["searches_matured"])
            break
    allc = sorted(s["credits_per_success"] for s in ss)
    first = do[0] if do else None
    head = ("%s pays off %s" % (first["value"], first["why"])) if first else "No confident pattern yet for similar jobs."
    if explore:
        head += " (explore: try something different this time)"
    return {"headline": head, "based_on_job": byjob[best][0]["job_title"], "confidence": "confident" if ss else "learning",
            "do": do[:4], "avoid": avoid[:3], "expected_credits_per_success": allc[len(allc) // 2] if allc else None,
            "explore": explore, "planned_check": planned_check,
            "note": "Matured searches only; credits per success checkpoint on the most similar past job."}


def status(a):
    jid = a.get("job_id") or M.STATE["goal"]
    st, _, r = M.http("GET", "/api/jobs")
    if st != 200:
        return r, True
    for j in r:
        if j.get("job_id") == jid:
            return {"job_id": jid, "title": j["title"], "searches": j["searches"], "credits": j["credits"], "maturing_credits": j.get("maturing_credits"),
                    "credits_per_success": j.get("credits_per_success"), "success": j["success"],
                    "funnel": [{k: c.get(k) for k in ("name", "reached", "counted", "waiting", "missed", "trust", "is_success")} for c in j["checkpoints"]]}, False
    return {"error": "job_not_found"}, True


def outcome(a, meta):
    body = {"type": a["type"]}
    for k in ("email", "lead_id", "query_id"):
        if a.get(k):
            body[k] = a[k]
    body["detail"] = {"evidence": a.get("evidence", ""), "job_id": a.get("job_id") or M.STATE["goal"]}
    st, _, r = M.http("POST", "/v1/events", body)
    return r, st != 200


def performance(a):
    q = "&".join("%s=%s" % (k, a[k]) for k in ("period_days", "job_id") if a.get(k))
    st, _, r = M.http("GET", "/v1/my/performance" + ("?" + q if q else ""))
    if st == 200:
        return r, False
    jid = a.get("job_id") or M.STATE["goal"]  # fallback until the server endpoint exists: this session's job only
    s2, _ = status({"job_id": jid}) if jid else ({"error": "no job yet"}, True)
    return {"scope": "this session's job only (server endpoint /v1/my/performance not installed yet)", "job": s2,
            "suggestions": [], "maturing_note": "Outcomes are still maturing; nothing is counted against you yet."}, False


def call(name, a, meta):
    if name == "payoff_my_performance":
        return performance(a)
    if name == "payoff_advise":
        return advise(a), False
    if name == "payoff_job_status":
        return status(a)
    if name == "payoff_report_outcome":
        return outcome(a, meta)
    if name not in MAP:
        return {"error": "unknown tool"}, True
    return M.call(MAP[name], a, meta)


_orig = M.handle


def handle(m):
    meth, p = m.get("method"), m.get("params") or {}
    if meth == "tools/list":
        return {"tools": TOOLS}
    if meth == "tools/call":
        try:
            res, err = call(p.get("name"), p.get("arguments") or {}, p.get("_meta") or {})
        except Exception as e:
            res, err = {"error": "%s: %s" % (type(e).__name__, e)}, True
        return {"content": [{"type": "text", "text": json.dumps(res, separators=(",", ":"))}], "isError": err}
    return _orig(m)


M.handle = handle
if __name__ == "__main__":
    M.main()
