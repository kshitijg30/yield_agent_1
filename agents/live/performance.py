"""Backend function for GET /v1/my/performance (agent key). Pure read over ledger; pasted into server.py via server_patch.py.txt."""
import time
import ledger as L


def my_performance(agent_id, period_days=None, job_id=None):
    mod = L.model()
    ag = L.one("SELECT display_name FROM agents WHERE agent_id=?", (agent_id,))
    name = ag["display_name"] if ag else agent_id
    now = mod["now"]
    mine = [c for c in mod["chains"] if name in (c["agents"] or []) and c["goal_id"]]
    if job_id:
        mine = [c for c in mine if c["goal_id"] == job_id]
    if period_days:
        mine = [c for c in mine if min([s["created_at"] for s in c["steps"]] or [now]) >= now - period_days * 86400]
    start = lambda c: min([s["created_at"] for s in c["steps"]] or [now])

    def rate(cs):
        m = [c for c in cs if c["maturity"]["status"] == "closed"]
        w = sum(c["success_weight"] for c in m)
        cr = sum(c["credits"] for c in m)
        return (round(cr / w, 2) if w else None), len(m), round(w, 2)

    jobs = []
    for gid in sorted({c["goal_id"] for c in mine}):
        g = L.one("SELECT * FROM goals WHERE goal_id=?", (gid,))
        if not g:
            continue
        v = L.job_view(g, mod)
        cs = [c for c in mine if c["goal_id"] == gid]
        cps, ms, w = rate(cs)
        jobs.append({"job_id": gid, "title": g["title"], "searches": sum(len(c["steps"]) for c in cs), "credits": round(sum(c["credits"] for c in cs), 2),
                     "funnel": [{k: x[k] for k in ("name", "reached", "counted", "waiting", "missed", "is_success")} for x in v["checkpoints"]],
                     "matured_searches": ms, "successes_matured": w, "credits_per_success": cps,
                     "maturing_credits": round(sum(c["credits"] for c in cs if c["maturity"]["status"] == "open"), 2)})
    cps, ms, w = rate(mine)
    weeks = {}
    for c in mine:
        k = L.week_start(start(c))
        x = weeks.setdefault(k, [])
        x.append(c)
    trend = []
    for k in sorted(weeks)[-8:]:
        a, n, ww = rate(weeks[k])
        trend.append({"week_start": k, "credits": round(sum(c["credits"] for c in weeks[k]), 2), "searches": sum(len(c["steps"]) for c in weeks[k]),
                      "matured_searches": n, "credits_per_success": a})
    gids = {c["goal_id"] for c in mine}
    others = [c for c in mod["chains"] if c["goal_id"] in gids and name not in (c["agents"] or [])]
    ocps, on, _ = rate(others)
    seg = {}
    for c in mine:
        if c["maturity"]["status"] != "closed" or c["results"] <= 0:
            continue
        for dim, val in (("country", c["country"]), ("industry", c["industry"]), ("search pattern", c["pattern"])):
            if val:
                s = seg.setdefault((dim, L._seg_label(dim, val)), [0, 0.0, 0.0])
                s[0] += 1; s[1] += c["success_weight"]; s[2] += c["credits"]
    ap = [{"dimension": d, "value": v, "matured_searches": n, "successes": round(w_, 2), "credits_per_success": round(cr / w_, 2) if w_ else None}
          for (d, v), (n, w_, cr) in seg.items() if n >= 3]
    ok = sorted([a for a in ap if a["credits_per_success"]], key=lambda a: a["credits_per_success"])
    zero = [a for a in ap if not a["credits_per_success"]]
    sug = []
    if ok:
        sug.append("Do more: %s %s (%s credits per success)." % (ok[0]["dimension"], ok[0]["value"], ok[0]["credits_per_success"]))
    bad = zero[0] if zero else (ok[-1] if len(ok) > 1 else None)
    if bad:
        sug.append("Do less: %s %s (%s)." % (bad["dimension"], bad["value"], "no successes in %d matured searches" % bad["matured_searches"] if not bad["credits_per_success"] else "%s credits per success" % bad["credits_per_success"]))
    if cps and ocps and cps > ocps * 1.2:
        sug.append("You spend %.1f× the credits per success of other agents on the same jobs; copy their approach mix." % (cps / ocps))
    maturing = round(sum(c["credits"] for c in mine if c["maturity"]["status"] == "open"), 2)
    return {"agent": name, "period_days": period_days, "jobs": jobs, "credits": round(sum(c["credits"] for c in mine), 2),
            "credits_per_success_matured": cps, "matured_searches": ms, "maturing_credits": maturing,
            "maturing_note": "%s credits are still inside their outcome window and are not counted against you yet." % maturing,
            "trend_weeks": trend, "previous_week_comparison": (trend[-2:] if len(trend) >= 2 else None),
            "vs_other_agents": {"others_credits_per_success": ocps, "others_matured_searches": on,
                                "verdict": None if not (cps and ocps) else ("better" if cps < ocps else "worse" if cps > ocps else "same")},
            "best_approaches": ok[:3], "worst_approaches": (zero + ok[::-1])[:3], "suggestions": sug[:3]}
