#!/usr/bin/env python3
"""Backdated DEMO history so value-that-matures can be shown. Everything written here has simulated=1; real rows are never touched.
Re-runs delete the previous simulated rows first (idempotent). Seeded RNG. Timestamps are relative to now.
Jobs are created through the same runtime draft path as real ones (claude -p haiku); a recorded draft is used if claude fails."""
import hashlib, json, math, os, random, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.umask(0o077)
import ledger as L

WEEKS = 12
LEARN_IDX = 4            # learnings applied from the 5th simulated week
DAY = 86400.0
RNG = random.Random(20261219)
NOW = time.time()
HERE = os.path.dirname(os.path.abspath(__file__))
REC = os.path.join(HERE, "recorded_drafts.json")

BUILTIN = {
 "j1": {"title": "Book calls with owners of CNC and manufacturing shops", "checkpoints": [
    {"name": "Named owner email found", "event_type": "email_found", "trust": "judged", "window_days": 1, "proof": "Yield sees a named work email for an owner in the search results"},
    {"name": "Added to outreach sequence", "event_type": "exported", "trust": "verified", "window_days": 3, "proof": "the lead appears in the outreach tool"},
    {"name": "First email delivered", "event_type": "email_sent", "trust": "verified", "window_days": 7, "proof": "the outreach tool confirms delivery"},
    {"name": "Owner replies", "event_type": "replied", "trust": "verified", "window_days": 14, "proof": "the reply lands in the outreach inbox"},
    {"name": "Quote-automation call booked", "event_type": "meeting_booked", "trust": "verified", "window_days": 30, "proof": "a calendar invite is created with the owner", "is_success": True}]},
 "j2": {"title": "Get robot-data buyers to agree to a pilot", "checkpoints": [
    {"name": "Buyer contact found", "event_type": "email_found", "trust": "judged", "window_days": 1, "proof": "Yield sees a named work email at the buying company"},
    {"name": "Intro email sent", "event_type": "email_sent", "trust": "verified", "window_days": 7, "proof": "the sent folder confirms the intro"},
    {"name": "Buyer replies", "event_type": "replied", "trust": "verified", "window_days": 14, "proof": "the reply reaches the outreach inbox"},
    {"name": "Sample dataset requested", "event_type": "dataset_requested", "trust": "verified", "window_days": 30, "proof": "the buyer asks for a sample in email or the shared drive"},
    {"name": "Pilot capture agreed", "event_type": "pilot_agreed", "trust": "verified", "window_days": 60, "proof": "a signed pilot or order form in the CRM", "is_success": True}]},
 "j3": {"title": "Cited answers users accept", "checkpoints": [
    {"name": "Sources returned", "event_type": "results_returned", "trust": "judged", "window_days": 0, "proof": "Yield sees non-empty results"},
    {"name": "Source cited in the answer", "event_type": "cited", "trust": "judged", "window_days": 0, "proof": "the answer quotes or links a returned source"},
    {"name": "User accepts the answer", "event_type": "answer_accepted", "trust": "verified", "window_days": 1, "proof": "the app logs a thumbs-up or no correction", "is_success": True}]},
}
TASKS = {
 "j1": "Book calls with owners of CNC machining and other manufacturing shops in the US, UK, Canada, Germany, India and the UAE by cold email, so we can pitch automated quoting.",
 "j2": "Find buyers of physical-world robot training data at humanoid, warehouse-robotics, autonomous-vehicle, drone and AI-data companies and get them to agree to a paid pilot capture.",
 "j3": "Answer research questions about companies with cited sources; an answer counts as good when the user accepts it.",
}


def get_draft(key):
    import server
    task = TASKS[key]
    d = None
    rec = json.load(open(REC)) if os.path.exists(REC) else {}
    if rec.get(key) and "--redraft" not in sys.argv:
        print("draft %s: reusing recorded claude draft (--redraft to ask claude again)" % key)
        return rec[key]
    try:
        d = server.draft_job(task, allow_template=False)
    except Exception:
        d = None
    if d:
        rec[key] = {"title": d["title"], "checkpoints": d["checkpoints"]}
        json.dump(rec, open(REC, "w"), indent=1)
        print("draft %s: claude (%d checkpoints)" % (key, len(d["checkpoints"])))
        return rec[key]
    print("draft %s: claude unavailable, using recorded draft" % key)
    return rec.get(key) or BUILTIN[key]


# ------------------------------------------------------------------ wipe previous simulated rows (only simulated=1 query/goal/agent/run rows)
def wipe():
    c = L.conn()
    q = "SELECT query_id FROM queries WHERE simulated=1"
    c.execute("DELETE FROM entities WHERE query_id IN (%s)" % q)
    c.execute("DELETE FROM query_refs WHERE query_id IN (%s)" % q)
    c.execute("DELETE FROM events WHERE query_id IN (%s) OR run_id LIKE 'sim\\_%%' ESCAPE '\\'" % q)
    gids = "SELECT goal_id FROM goals WHERE simulated=1"
    c.execute("DELETE FROM checkpoint_hits WHERE goal_id IN (%s) OR simulated=1 AND query_id IN (%s)" % (gids, q))
    c.execute("DELETE FROM checkpoints WHERE goal_id IN (%s)" % gids)
    c.execute("DELETE FROM queries WHERE simulated=1")
    c.execute("DELETE FROM runs WHERE simulated=1")
    c.execute("DELETE FROM goals WHERE simulated=1")
    c.execute("DELETE FROM agents WHERE simulated=1")
    c.commit()


def norm(d):
    m = sum(d.values()) / len(d)
    return {k: v / m for k, v in d.items()}


H = lambda *a: hashlib.sha1("|".join(map(str, a)).encode()).hexdigest()
CNAME = {"USA": "the US", "GBR": "the UK", "CAN": "Canada", "DEU": "Germany", "IND": "India", "ARE": "the UAE", "SGP": "Singapore"}

SEG = {
 "j1": {"country": norm({"USA": 1.35, "GBR": 1.2, "CAN": 1.05, "ARE": 0.8, "IND": 0.6, "DEU": 0.55}),
        "industry": norm({"CNC machining shops": 1.0, "sheet metal fabricators": 1.1, "plastics manufacturers": 0.85, "auto parts suppliers": 1.15,
                          "printing companies": 0.6, "electronics assemblers": 0.9}),
        "pattern": norm({"companies > people > contacts": 1.0, "hiring signals > people > contacts": 1.3, "people > contacts": 0.75}),
        "agent": norm({"sim-sdr-a": 1.15, "sim-sdr-b": 0.85}), "r": 0.050, "s": 0.016, "per_week": 36},
 "j2": {"country": norm({"USA": 1.4, "GBR": 1.1, "CAN": 0.95, "SGP": 0.9, "DEU": 0.6}),
        "industry": norm({"humanoid robot companies": 1.25, "warehouse robotics companies": 1.1, "autonomous vehicle companies": 0.9,
                          "drone companies": 0.7, "AI data vendors": 1.05}),
        "pattern": norm({"companies > people > contacts": 1.0, "people > contacts": 0.8}),
        "agent": norm({"sim-buyer-scout": 1.1, "sim-sdr-b": 0.9}), "r": 0.045, "s": 0.014, "per_week": 22},
 "j3": {"country": norm({"USA": 1.2, "GBR": 1.0, "IND": 0.85, "DEU": 0.95}),
        "industry": norm({"SaaS companies": 1.15, "logistics providers": 0.9, "clinics": 0.8, "law firms": 0.95, "fintech startups": 1.2}),
        "pattern": norm({"companies": 1.0, "hiring signals": 0.85}),
        "agent": norm({"sim-answer-a": 1.15, "sim-answer-b": 0.85}), "r": 0.45, "s": 0.16, "per_week": 40},
}
AGENTS = {"sim-sdr-a": "Outbound agent A (demo)", "sim-sdr-b": "Outbound agent B (demo)", "sim-buyer-scout": "Buyer scout (demo)",
          "sim-answer-a": "Answer agent A (demo)", "sim-answer-b": "Answer agent B (demo)"}
TITLES = ["owner", "founder", "managing director", "ceo"]
OPS = {"email_found", "exported", "email_sent", "results_returned"}


def combos(job):
    s = SEG[job]
    return [(c, i, p, a) for c in s["country"] for i in s["industry"] for p in s["pattern"] for a in s["agent"]]


def factor(job, cb):
    s = SEG[job]
    return s["country"][cb[0]] * s["industry"][cb[1]] * s["pattern"][cb[2]] * s["agent"][cb[3]]


def cum_rates(job, cps, f):
    """cumulative probability per lead of reaching checkpoint k (nested, so one uniform draw decides the whole path)."""
    s = SEG[job]
    r, sc = min(0.45 if job == "j3" else 0.30, s["r"] * f), s["s"] * f
    if job == "j3":
        r, sc = min(0.8, s["r"] * f), min(0.5, s["s"] * f)
    sc = min(sc, r)
    out = [1.0]
    outcome_idx = [i for i, c in enumerate(cps) if i > 0 and c["event_type"] not in OPS]
    ops_seen = 0
    for i, c in enumerate(cps):
        if i == 0:
            continue
        if i in outcome_idx:
            j, m = outcome_idx.index(i), len(outcome_idx)
            out.append(r if m == 1 else r * (sc / r) ** (j / (m - 1)))
        else:
            out.append(max(r, 0.92 - 0.08 * ops_seen))
            ops_seen += 1
    for i in range(1, len(out)):
        out[i] = min(out[i], out[i - 1])
    return out


def lags(cps):
    """cumulative time (days after the search) a lead reaches each checkpoint (sampled)."""
    t, out = 0.0, [0.0]
    for i in range(1, len(cps)):
        w, wp = cps[i]["window_days"], cps[i - 1]["window_days"]
        delta = max(w - wp, 0.04)
        lag = min(0.9 * delta, 0.25 * delta + RNG.expovariate(1.0 / (0.3 * delta)))
        t = t + lag
        cap = 0.9 * w if w > 0 else 0.03
        t = min(t, cap)
        if i == len(cps) - 1 and w >= 5:
            t = max(t, min(3.0, 0.9 * w))
        t = max(t, out[-1] + 60.0 / DAY)
        out.append(t)
    return out


def main():
    L.init()
    with L.WLOCK:
        wipe()
        L.conn().commit()
    c = L.conn()
    # source pools (real rows, read-only)
    comp, pers = {}, []
    for r in L.rows("SELECT name, company, country FROM entities e JOIN queries q USING(query_id) WHERE q.simulated=0 AND kind='company' AND name!='' LIMIT 20000"):
        comp.setdefault(L.iso(r["country"] or ""), []).append(r["name"])
    for r in L.rows("SELECT name, title FROM entities e JOIN queries q USING(query_id) WHERE q.simulated=0 AND kind='person' AND name!='' LIMIT 8000"):
        pers.append((r["name"], r["title"] or "Owner"))
    allc = [n for v in comp.values() for n in v] or ["Acme Works"]
    pers = pers or [("Alex Morgan", "Owner")]
    for aid, nm in AGENTS.items():
        c.execute("INSERT OR REPLACE INTO agents(agent_id,display_name,owner,purpose,created_at,simulated) VALUES(?,?,?,?,?,1)",
                  (aid, nm, "", "Demo agent (simulated history)", NOW - 90 * DAY))
    # weeks
    gm = time.gmtime(NOW)
    m0 = NOW - (gm.tm_wday * DAY + gm.tm_hour * 3600 + gm.tm_min * 60 + gm.tm_sec)   # Monday 00:00 UTC this week
    weeks = [(m0 - (WEEKS - 1 - w) * 7 * DAY, m0 - (WEEKS - 1 - w) * 7 * DAY + 7 * DAY) for w in range(WEEKS)]
    L.write("INSERT OR REPLACE INTO meta(k,v) VALUES('learning_applied_ts',?)", (str(weeks[LEARN_IDX][0] + 3600),))
    stats = {}
    jobs = {}
    for key in ("j1", "j2", "j3"):
        d = get_draft(key)
        cps = L.normalize_checkpoints(d["checkpoints"])
        succ = next(x for x in cps if x["is_success"])
        for x in cps:
            if x["is_success"] and x["trust"] == "self":
                x["trust"] = "verified"
        g = L.create_job(d["title"], TASKS[key], cps, None, {"j1": 15, "j2": 5, "j3": 100}[key], "demo", simulated=1,
                         drafted_by="agent", created_at=weeks[0][0])
        jobs[key] = (g["goal_id"], L.job_checkpoints(g["goal_id"]))
    qrows, erows, evrows, runrows, refs = [], [], [], [], []

    def add_q(qid, agent, run, step, parent, ep, body, cnt, cr, ts, gid, root, trace, status=200):
        qrows.append((qid, agent, run, step, parent, ep, "replay", json.dumps(body), status, cnt, cr, 700 + int(RNG.random() * 2000), ts, gid,
                      step, "declared", 1.0, json.dumps(trace), "skip", root, 1))

    def pick_name(cty):
        pool = comp.get(cty) or allc
        return RNG.choice(pool)

    for key in ("j1", "j2", "j3"):
        gid, cprow = jobs[key]
        cps = [dict(name=x["name"], event_type=x["event_type"], trust=x["trust"], window_days=x["window_days"],
                    checkpoint_id=x["checkpoint_id"], is_success=x["is_success"]) for x in cprow]
        cbs = combos(key)
        fs = [factor(key, cb) for cb in cbs]
        wpost = [f ** 2.6 for f in fs]
        n_chain = n_succ = 0
        for w, (t0, t1) in enumerate(weeks):
            frac = min(1.0, (NOW - 120 - t0) / (t1 - t0))
            n = int(round(SEG[key]["per_week"] * frac * RNG.uniform(0.9, 1.1)))
            for _ in range(n):
                explore = RNG.random() < 0.05
                if w < LEARN_IDX or explore:
                    cb = RNG.choice(cbs)
                else:
                    cb = RNG.choices(cbs, weights=wpost)[0]
                f = factor(key, cb)
                cty, ind, pat, agent = cb
                ts = t0 + RNG.random() * (t1 - t0) * frac
                if ts > NOW - 120:
                    ts = NOW - 120 - RNG.random() * 3600
                cid = H(key, w, n_chain, RNG.random())[:10]
                run = "sim_run_" + cid
                root = "q_" + H("q", cid, 0)[:10]
                trace = {"industry": ind}
                if explore:
                    trace["explore"] = 1
                n_chain += 1
                runrows.append((run, agent, "Simulated: %s in %s" % (ind, CNAME.get(cty, cty)), ts, ts + 120, "done", gid, 1))
                cname = CNAME.get(cty, cty)
                step_txt = "Find owners of %s in %s" % (ind, cname)
                wasted = RNG.random() < 0.03
                if key == "j3":
                    k = RNG.choice([5, 5, 6, 7])
                    ep = "company/search" if pat == "companies" else "job/search"
                    body = {"filters": {"op": "and", "conditions": [{"field": "locations.country", "type": "in", "value": [cty]}]},
                            "search": {"query": ind}, "limit": k}
                    cnt = 0 if wasted else k
                    add_q(root, agent, run, "Research %s in %s for a customer question" % (ind, cname), None, ep, body, cnt, round(cnt * 0.03, 2), ts, gid, root, trace)
                    for e in range(cnt):
                        nm = pick_name(cty)
                        lid = H("e", root, e)[:12]
                        erows.append((lid, root, "job" if ep == "job/search" else "company", nm, nm, H("d", lid)[:6] + ".example", "", "", "", cty))
                    if not wasted:
                        cum = cum_rates(key, cps, f)
                        u = RNG.random()
                        tl = lags(cps)
                        for i in range(1, len(cps)):
                            if cps[i]["event_type"] == "results_returned" or u > cum[i]:
                                continue
                            et = ts + tl[i] * DAY + 5
                            if et <= NOW - 1:
                                evrows.append(("evs_" + H("ev", root, i)[:12], et, agent, run, root, None, cps[i]["event_type"],
                                               json.dumps({"checkpoint_id": cps[i]["checkpoint_id"], "evidence": "simulated"}), 1, "query_id",
                                               "verified" if cps[i]["trust"] == "verified" else cps[i]["trust"]))
                    continue
                # lead-based chains
                steps = []
                if pat == "hiring signals > people > contacts":
                    steps.append(("job/search", {"filters": {"op": "and", "conditions": [{"field": "location.country", "type": "in", "value": [cty]}]},
                                                 "search": {"query": ind}, "limit": 25}, 25, 0.75, "Find %s hiring in %s" % (ind, cname)))
                if pat.startswith("companies"):
                    steps.append(("company/search", {"filters": {"op": "and", "conditions": [{"field": "locations.country", "type": "in", "value": [cty]}]},
                                                     "search": {"query": ind}, "limit": 25}, RNG.randint(18, 25), 0.75, step_txt))
                if pat.startswith("hiring"):
                    pass
                steps.append(("person/search", {"filters": {"op": "or", "conditions": [{"field": "experience.employment_details.current.title", "type": "(.)", "value": t} for t in TITLES]}},
                              RNG.randint(18, 25), 6.25, "Find the owners and decision-makers" if len(steps) else step_txt))
                n_em = 0 if wasted else RNG.randint(5, 14)
                steps.append(("person/contact/enrich", {"professional_network_profile_urls": ["sim"] * 25}, n_em, 25.0, "Get work emails for those people"))
                parent, qids = None, []
                for si, (ep, body, cnt, cr, txt) in enumerate(steps):
                    qid = root if si == 0 else "q_" + H("q", cid, si)[:10]
                    qids.append(qid)
                    if wasted and si == 0:
                        cnt = 0
                    elif wasted:
                        cnt = 0
                    add_q(qid, agent, run, txt, parent, ep, body, cnt, 0 if wasted and si else cr, ts + si * 35, gid, root, trace)
                    if cnt and ep != "person/contact/enrich":
                        for e in range(cnt):
                            lid = H("e", qid, e)[:12]
                            if ep == "person/search":
                                pn = RNG.choice(pers)
                                erows.append((lid, qid, "person", pn[0], pick_name(cty), H("d", lid)[:6] + ".example", "", "https://sim.example/in/" + lid, pn[1], cty))
                            else:
                                nm = pick_name(cty)
                                erows.append((lid, qid, "job" if ep == "job/search" else "company", nm, nm, H("d", lid)[:6] + ".example", "", "", "", cty))
                    parent = qid
                if wasted:
                    continue
                enq = qids[-1]
                cum = cum_rates(key, cps, f)
                for e in range(n_em):
                    lid = H("lead", enq, e)[:12]
                    pn = RNG.choice(pers)
                    dom = H("d", lid)[:6] + ".example"
                    erows.append((lid, enq, "contact", pn[0], pick_name(cty), dom, "sim%s@%s" % (H("m", lid)[:6], dom), "https://sim.example/in/" + lid, pn[1], cty))
                    u = RNG.random()
                    tl = lags(cps)
                    for i in range(len(cps)):
                        if u > cum[i] or cps[i]["event_type"] == "results_returned":
                            continue
                        et = ts + 2 * 35 + 4 + tl[i] * DAY
                        if et > NOW - 1:
                            continue
                        tr = "judged" if i == 0 and cps[i]["trust"] != "verified" else ("verified" if cps[i]["trust"] == "verified" else cps[i]["trust"])
                        evrows.append(("evs_" + H("ev", lid, i)[:12], et, agent, run, enq, lid, cps[i]["event_type"],
                                       json.dumps({"checkpoint_id": cps[i]["checkpoint_id"], "email_domain": dom}), 1, "query_id", tr))
        stats[key] = n_chain
    c.executemany("INSERT INTO queries(query_id,agent_id,run_id,step,parent_query_id,endpoint,mode,request_json,status_code,result_count,credits_est,"
                  "latency_ms,created_at,goal_id,intent,intent_source,intent_confidence,trace_json,infer_state,root_query_id,simulated) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", qrows)
    c.executemany("INSERT OR IGNORE INTO entities VALUES(?,?,?,?,?,?,?,?,?,?)", erows)
    c.executemany("INSERT OR IGNORE INTO runs(run_id,agent_id,goal,started_at,ended_at,status,goal_id,simulated) VALUES(?,?,?,?,?,?,?,?)", runrows)
    c.executemany("INSERT OR IGNORE INTO events(event_id,ts,agent_id,run_id,query_id,lead_id,type,detail_json,simulated,match_method,trust) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?,?)", evrows)
    c.commit()
    L.bump()
    n = L.recompute_hits()
    print("simulated chains per job:", stats, "| queries", len(qrows), "entities", len(erows), "events", len(evrows), "hits(all)", n)


if __name__ == "__main__":
    main()
