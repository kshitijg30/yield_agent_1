"""Payoff ledger: SQLite schema, fingerprints, entity extraction, queries, verdicts. stdlib only."""
import hashlib, json, os, sqlite3, threading, time
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
VAR = os.environ.get("YIELD_VAR") or os.path.join(HERE, "var")
DB_PATH = os.path.join(VAR, "yield.db")
OUTCOMES = ("replied", "meeting_booked", "deal_won")
EVENT_TYPES = ("exported", "email_drafted", "email_sent", "bounced", "replied",
               "meeting_booked", "deal_won", "discarded", "note", "email_found", "cited", "answer_accepted", "custom")
CP_TYPES = EVENT_TYPES + ("results_returned",)   # results_returned is derived from recorded search results, never posted
TRUSTS = ("self", "judged", "verified")
RANK = {"self": 0, "judged": 1, "verified": 2}
DAY = 86400.0
GRACE = 3600.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS agents(agent_id TEXT PRIMARY KEY, display_name TEXT, owner TEXT, purpose TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS runs(run_id TEXT PRIMARY KEY, agent_id TEXT, goal TEXT, started_at REAL, ended_at REAL, status TEXT, goal_id TEXT);
CREATE TABLE IF NOT EXISTS goals(goal_id TEXT PRIMARY KEY, title TEXT, success_metric TEXT, target INT, owner TEXT, status TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS queries(query_id TEXT PRIMARY KEY, agent_id TEXT, run_id TEXT, step TEXT, parent_query_id TEXT,
  endpoint TEXT, mode TEXT, request_json TEXT, status_code INT, result_count INT, credits_est REAL, latency_ms INT, created_at REAL,
  goal_id TEXT, intent TEXT, intent_source TEXT, intent_confidence REAL, inferred_intent TEXT, suggested_goal_id TEXT,
  suggested_goal_title TEXT, infer_state TEXT, infer_tries INT DEFAULT 0, trace_json TEXT, root_query_id TEXT, credits_note TEXT);
CREATE TABLE IF NOT EXISTS entities(lead_id TEXT, query_id TEXT, kind TEXT, name TEXT, company TEXT, domain TEXT, email TEXT,
  profile_url TEXT, title TEXT, country TEXT, PRIMARY KEY(lead_id, query_id));
CREATE TABLE IF NOT EXISTS events(event_id TEXT PRIMARY KEY, ts REAL, agent_id TEXT, run_id TEXT, query_id TEXT, lead_id TEXT,
  type TEXT, detail_json TEXT, simulated INT DEFAULT 0, match_method TEXT);
CREATE TABLE IF NOT EXISTS query_refs(query_id TEXT, ext_id TEXT, PRIMARY KEY(query_id, ext_id));
CREATE INDEX IF NOT EXISTS ix_q_agent ON queries(agent_id, created_at);
CREATE INDEX IF NOT EXISTS ix_q_run ON queries(run_id);
CREATE INDEX IF NOT EXISTS ix_e_email ON entities(email);
CREATE INDEX IF NOT EXISTS ix_e_domain ON entities(domain);
CREATE INDEX IF NOT EXISTS ix_e_lead ON entities(lead_id);
CREATE INDEX IF NOT EXISTS ix_ev_q ON events(query_id);
CREATE INDEX IF NOT EXISTS ix_ev_lead ON events(lead_id);
CREATE TABLE IF NOT EXISTS checkpoints(checkpoint_id TEXT PRIMARY KEY, goal_id TEXT, ord INT, name TEXT, event_type TEXT, trust TEXT,
  window_days REAL, is_success INT DEFAULT 0, weight REAL DEFAULT 1, proof TEXT);
CREATE TABLE IF NOT EXISTS checkpoint_hits(hit_id TEXT PRIMARY KEY, goal_id TEXT, checkpoint_id TEXT, lead_id TEXT, query_id TEXT,
  root_query_id TEXT, share REAL, ts REAL, trust TEXT, evidence TEXT, simulated INT DEFAULT 0, counted INT DEFAULT 0, event_id TEXT);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE INDEX IF NOT EXISTS ix_cp_goal ON checkpoints(goal_id);
CREATE INDEX IF NOT EXISTS ix_hit_root ON checkpoint_hits(root_query_id);
CREATE INDEX IF NOT EXISTS ix_hit_goal ON checkpoint_hits(goal_id);
"""

_local = threading.local()
WLOCK = threading.RLock()


def conn():
    c = getattr(_local, "c", None)
    if c is None:
        os.makedirs(VAR, exist_ok=True)
        new = not os.path.exists(DB_PATH)
        c = sqlite3.connect(DB_PATH, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        if new:
            os.chmod(DB_PATH, 0o600)
        _local.c = c
    return c


MIGRATE = {"runs": [("goal_id", "TEXT"), ("simulated", "INT DEFAULT 0")],
           "events": [("match_method", "TEXT"), ("trust", "TEXT")],
           "goals": [("drafted_by", "TEXT"), ("task", "TEXT"), ("locked_at", "REAL"), ("template", "TEXT"), ("simulated", "INT DEFAULT 0")],
           "agents": [("simulated", "INT DEFAULT 0")],
           "queries": [("goal_id", "TEXT"), ("intent", "TEXT"), ("intent_source", "TEXT"), ("intent_confidence", "REAL"),
                       ("inferred_intent", "TEXT"), ("suggested_goal_id", "TEXT"), ("suggested_goal_title", "TEXT"),
                       ("infer_state", "TEXT"), ("infer_tries", "INT DEFAULT 0"), ("trace_json", "TEXT"), ("root_query_id", "TEXT"), ("credits_note", "TEXT"),
                       ("simulated", "INT DEFAULT 0")]}


def backfill_roots():
    c = conn()
    par = {r[0]: r[1] for r in c.execute("SELECT query_id, parent_query_id FROM queries")}
    todo = [r[0] for r in c.execute("SELECT query_id FROM queries WHERE root_query_id IS NULL")]
    for q in todo:
        r, seen = q, set()
        while par.get(r) and par[r] in par and r not in seen:
            seen.add(r)
            r = par[r]
        c.execute("UPDATE queries SET root_query_id=? WHERE query_id=?", (r, q))
    c.commit()


def init():
    with WLOCK:
        conn().executescript(SCHEMA)
        for t, cols in MIGRATE.items():
            have = {r[1] for r in conn().execute("PRAGMA table_info(%s)" % t)}
            for c, ty in cols:
                if c not in have:
                    conn().execute("ALTER TABLE %s ADD COLUMN %s %s" % (t, c, ty))
        conn().execute("CREATE INDEX IF NOT EXISTS ix_q_goal ON queries(goal_id)")
        conn().execute("CREATE INDEX IF NOT EXISTS ix_q_root ON queries(root_query_id)")
        backfill_roots()
        conn().execute("UPDATE queries SET infer_state=NULL WHERE infer_state='running'")
        conn().execute("UPDATE events SET trust=CASE WHEN simulated=1 THEN 'verified' WHEN type='email_found' THEN 'judged' "
                       "ELSE 'self' END WHERE trust IS NULL")
        conn().execute("CREATE INDEX IF NOT EXISTS ix_q_sim ON queries(simulated)")
        conn().commit()
        migrate_goals_v3()
    for ext in ("", "-wal", "-shm"):
        p = DB_PATH + ext
        if os.path.exists(p):
            os.chmod(p, 0o600)


def rows(sql, args=()):
    return [dict(r) for r in conn().execute(sql, args).fetchall()]


def one(sql, args=()):
    r = conn().execute(sql, args).fetchone()
    return dict(r) if r else None


_GEN = [0]


def bump():
    _GEN[0] += 1


def write(sql, args=()):
    with WLOCK:
        c = conn()
        c.execute(sql, args)
        c.commit()
        _GEN[0] += 1


# per-request switch: ?history=0 excludes simulated rows everywhere
_H = threading.local()


def hist():
    return getattr(_H, "on", True)


def set_hist(on):
    _H.on = bool(on)


def simw(alias="", pre=" AND "):
    return "" if hist() else "%s%ssimulated=0" % (pre, alias + "." if alias else "")


# ---------------------------------------------------------------- fingerprints / entities
def fingerprint(email=None, profile_url=None, domain=None):
    for v in (email, profile_url, domain):
        if v and str(v).strip():
            return hashlib.sha1(str(v).strip().lower().encode()).hexdigest()[:12]
    return None


def host_of(url):
    if not url:
        return ""
    u = url if "//" in url else "//" + url
    h = (urlparse(u).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def _g(d, *path):
    for p in path:
        if isinstance(d, dict):
            d = d.get(p)
        elif isinstance(d, list) and isinstance(p, int) and len(d) > p:
            d = d[p]
        else:
            return None
    return d


def _ent(kind, name="", company="", domain="", email="", profile_url="", title="", country=""):
    email = (email or "").strip().lower()
    domain = (domain or "").strip().lower()
    lid = fingerprint(email, profile_url, domain)
    return {"lead_id": lid, "kind": kind, "name": name or "", "company": company or "", "domain": domain,
            "email": email, "profile_url": profile_url or "", "title": title or "", "country": country or ""}


def extract_entities(endpoint, resp, person_lookup=None):
    """Turn a Crustdata response into entity dicts. person_lookup(url)->(name,company,domain,title,country) optional."""
    out = []
    if not isinstance(resp, (dict, list)):
        return out
    if endpoint.startswith("company/search"):
        for c in (resp.get("companies") or [] if isinstance(resp, dict) else []):
            b = c.get("basic_info") or {}
            dom = (b.get("primary_domain") or host_of(b.get("website")) or "")
            out.append(_ent("company", b.get("name"), b.get("name"), dom, "",
                            b.get("professional_network_url") or "", "", _g(c, "locations", "country")))
    elif endpoint.startswith("person/search"):
        for p in (resp.get("profiles") or [] if isinstance(resp, dict) else []):
            cur = _g(p, "experience", "employment_details", "current") or []
            cur = cur[0] if cur else {}
            out.append(_ent("person", _g(p, "basic_profile", "name"), cur.get("name"),
                            host_of(cur.get("company_website")), "",
                            _g(p, "social_handles", "professional_network_identifier", "profile_url"),
                            _g(p, "basic_profile", "current_title"), _g(p, "basic_profile", "location", "country")))
    elif endpoint.startswith("person/contact/enrich"):
        items = resp if isinstance(resp, list) else (resp.get("results") or resp.get("contacts") or [])
        for m in items:
            url = m.get("matched_on") or ""
            emails = []
            for mm in m.get("matches") or []:
                for be in _g(mm, "person_data", "contact", "business_emails") or []:
                    if be.get("email"):
                        emails.append(be["email"])
            info = person_lookup(url) if person_lookup else None
            name, company, domain, title, country = info if info else ("", "", "", "", "")
            if emails:
                for em in emails[:3]:
                    out.append(_ent("contact", name, company, domain or em.split("@")[-1], em, url, title, country))
            elif url:
                out.append(_ent("contact", name, company, domain, "", url, title, country))
    elif endpoint.startswith("job/search"):
        for j in (resp.get("job_listings") or [] if isinstance(resp, dict) else []):
            b = _g(j, "company", "basic_info") or {}
            dom = b.get("primary_domain") or host_of(b.get("website"))
            out.append(_ent("job", b.get("name"), b.get("name"), dom, "", _g(j, "job_details", "url"),
                            _g(j, "job_details", "title"), _g(j, "location", "country")))
    return [e for e in out if e["lead_id"]]


# ---------------------------------------------------------------- countries + simple filters
COUNTRY = {"IND": ["india"], "USA": ["united states", "usa", "us", "united states of america", "america"], "DEU": ["germany"],
           "GBR": ["united kingdom", "uk", "great britain", "england"], "ARE": ["united arab emirates", "uae"],
           "SGP": ["singapore"], "AUS": ["australia"], "CAN": ["canada"], "FRA": ["france"], "NLD": ["netherlands"],
           "ITA": ["italy"], "ESP": ["spain"], "JPN": ["japan"], "CHN": ["china"], "BRA": ["brazil"], "MEX": ["mexico"],
           "POL": ["poland"], "SAU": ["saudi arabia"], "QAT": ["qatar"], "IDN": ["indonesia"], "MYS": ["malaysia"],
           "HKG": ["hong kong"], "KOR": ["south korea", "korea"], "ZAF": ["south africa"], "NZL": ["new zealand"],
           "IRL": ["ireland"], "CHE": ["switzerland"], "SWE": ["sweden"], "TUR": ["turkey", "turkiye"], "THA": ["thailand"],
           "VNM": ["vietnam"], "PHL": ["philippines"], "EGY": ["egypt"], "NGA": ["nigeria"], "KEN": ["kenya"],
           "ISR": ["israel"], "BEL": ["belgium"], "AUT": ["austria"], "DNK": ["denmark"], "NOR": ["norway"],
           "FIN": ["finland"], "PRT": ["portugal"], "ARG": ["argentina"], "CHL": ["chile"], "COL": ["colombia"],
           "BGD": ["bangladesh"], "LKA": ["sri lanka"], "PAK": ["pakistan"], "NPL": ["nepal"], "KWT": ["kuwait"],
           "OMN": ["oman"], "BHR": ["bahrain"], "RUS": ["russia"], "UKR": ["ukraine"], "CZE": ["czech republic", "czechia"]}
NAME2ISO = {n: k for k, v in COUNTRY.items() for n in v}


def iso(v):
    v = str(v).strip()
    if v.upper() in COUNTRY:
        return v.upper()
    return NAME2ISO.get(v.lower(), v.upper())


def country_name(code):
    return COUNTRY.get(iso(code), [str(code)])[0].title() if iso(code) in COUNTRY else str(code)


def _lst(v):
    return v if isinstance(v, list) else [v]


def simple_conds(d):
    acc = []
    for k, v in d.items():
        kl = k.lower()
        if v in (None, "", []):
            continue
        if kl in ("country", "countries", "location", "locations"):
            acc.append(("locations.country", "in", _lst(v)))
        elif kl in ("title", "titles", "job_title", "job_titles"):
            acc.append(("current_title", "(.)", _lst(v)))
        elif kl in ("company_id", "company_ids", "crustdata_company_id"):
            acc.append(("experience.employment_details.current.crustdata_company_id", "in", _lst(v)))
        elif kl in ("min_staff", "min_headcount", "min_employees"):
            acc.append(("headcount", "=>", v))
        elif kl in ("max_staff", "max_headcount", "max_employees"):
            acc.append(("headcount", "=<", v))
        elif kl in ("industry", "industries"):
            acc.append(("industry", "(.)", _lst(v)))
        else:
            acc.append(("keyword", "(.)", _lst(v)))
    return acc


# ---------------------------------------------------------------- humanise filters
_REAL_KEYS = ("field", "column", "conditions", "filters", "and", "or", "op")


def leaf_conditions(f, acc=None):
    acc = [] if acc is None else acc
    if isinstance(f, dict) and f and not any(k in f for k in _REAL_KEYS):
        acc.extend(simple_conds(f))
        return acc
    if isinstance(f, dict):
        if "field" in f or "column" in f:
            acc.append((str(f.get("field") or f.get("column")), str(f.get("type") or f.get("op") or "="), f.get("value")))
        for k in ("conditions", "filters"):
            if isinstance(f.get(k), dict):
                leaf_conditions(f[k], acc)
            if isinstance(f.get(k), list):
                for x in f[k]:
                    leaf_conditions(x, acc)
        for k, v in f.items():
            if k in ("and", "or") and isinstance(v, list):
                for x in v:
                    leaf_conditions(x, acc)
    elif isinstance(f, list):
        for x in f:
            leaf_conditions(x, acc)
    return acc


_OPS = {"in": "is one of", "=": "is", "(.)": "contains", "[.]": "contains", "=>": "is at least", ">": "is more than",
        "=<": "is at most", "<": "is less than", "!=": "is not", "not_in": "is not one of", "contains": "contains"}


def humanize(body):
    if not isinstance(body, dict):
        return []
    out = []
    for field, op, val in leaf_conditions(body.get("filters")):
        label = field.split(".")[-1].replace("_", " ")
        if len(field.split(".")) > 2 and field.split(".")[-2] not in ("current", "basic_info"):
            label = field.split(".")[-2].replace("_", " ") + " " + label
        v = ", ".join(map(str, val)) if isinstance(val, list) else str(val)
        out.append("%s %s %s" % (label, _OPS.get(op, op), v))
    s = body.get("search")
    if isinstance(s, dict) and s.get("query"):
        out.append('keywords: "%s"' % s["query"])
    if body.get("limit"):
        out.append("up to %s results" % body["limit"])
    urls = body.get("professional_network_profile_urls")
    if urls:
        out.append("contact details for %d profile(s)" % len(urls))
    return out


# ---------------------------------------------------------------- queries + verdicts
def verdict(q, actions, outcomes, now=None):
    now = now or time.time()
    n = q["result_count"] or 0
    credits = q["credits_est"] or 0
    if (q["status_code"] or 200) >= 400:
        return "Wasted", "The request was blocked or failed (HTTP %s), nothing came back." % q["status_code"]
    if n == 0:
        return "Wasted", "The search returned nothing."
    replies = outcomes.get("replied", 0)
    meet = outcomes.get("meeting_booked", 0) + outcomes.get("deal_won", 0)
    if replies >= 1 and credits / replies > 50:
        return "Expensive", "%.1f credits per reply is above the 50 limit." % (credits / replies)
    if replies >= 1 or meet >= 1:
        return "Paid off", "%d repl%s, %d meeting/deal outcome(s)." % (replies, "y" if replies == 1 else "ies", meet)
    if sum(actions.values()) > 0:
        return "In progress", "Leads were used (%s) but no reply or meeting yet." % ", ".join(sorted(actions))
    if now - q["created_at"] > 86400:
        return "Unused", "Results came back but nobody acted on them within 24 hours."
    return "In progress", "Results are in; nothing has been done with them yet (still inside the 24h window)."


def query_rows(where="", args=(), limit=200):
    if not hist():
        where = (where + " AND simulated=0") if where else "WHERE simulated=0"
    qs = rows("SELECT * FROM queries %s ORDER BY created_at DESC LIMIT ?" % where, tuple(args) + (limit,))
    if not qs:
        return []
    ids = [q["query_id"] for q in qs]
    ph = ",".join("?" * len(ids))
    roots = sorted({q["root_query_id"] or q["query_id"] for q in qs})
    rph = ",".join("?" * len(roots))
    chain_acts = {}
    for r in rows("SELECT q.root_query_id root, e.type, COUNT(*) n FROM events e JOIN queries q ON q.query_id=e.query_id "
                  "WHERE q.root_query_id IN (%s) GROUP BY q.root_query_id, e.type" % rph, roots):
        chain_acts.setdefault(r["root"], {})[r["type"]] = r["n"]
    ents = {r["query_id"]: r for r in rows(
        "SELECT query_id, COUNT(DISTINCT lead_id) leads, SUM(CASE WHEN email!='' THEN 1 ELSE 0 END) emails "
        "FROM entities WHERE query_id IN (%s) GROUP BY query_id" % ph, ids)}
    acts = {}
    for r in rows("SELECT query_id, type, COUNT(*) n FROM events WHERE query_id IN (%s) GROUP BY query_id, type" % ph, ids):
        acts.setdefault(r["query_id"], {})[r["type"]] = r["n"]
    out = []
    for q in qs:
        own = acts.get(q["query_id"], {})
        a = chain_acts.get(q["root_query_id"] or q["query_id"], {})
        a_nonote = {k: v for k, v in a.items() if k not in ("note", "email_found")}
        o = {k: a.get(k, 0) for k in OUTCOMES}
        v, why = verdict(q, a_nonote, o)
        q["own_actions"] = own
        e = ents.get(q["query_id"], {})
        try:
            q["request"] = json.loads(q.pop("request_json") or "{}")
        except ValueError:
            q["request"] = {}
        q.pop("trace_json", None)
        q.pop("infer_state", None)
        q.pop("infer_tries", None)
        q.update(leads=e.get("leads") or 0, emails=e.get("emails") or 0, actions=a, outcomes=o, verdict=v, verdict_reason=why)
        out.append(q)
    return out


def agent_stats(agent_id=None):
    where = "WHERE agent_id=?" if agent_id else ""
    a = (agent_id,) if agent_id else ()
    if not hist():
        where = (where + " AND simulated=0") if where else "WHERE simulated=0"
    r = one("SELECT COUNT(*) queries, COALESCE(SUM(credits_est),0) credits FROM queries " + where, a)
    runs = one("SELECT COUNT(*) n FROM runs " + where, a)["n"]
    leads = one("SELECT COUNT(DISTINCT lead_id) n FROM entities WHERE query_id IN (SELECT query_id FROM queries %s)" % where, a)["n"]
    emails = one("SELECT COUNT(DISTINCT email) n FROM entities WHERE email!='' AND query_id IN (SELECT query_id FROM queries %s)" % where, a)["n"]
    ev = {x["type"]: x["n"] for x in rows("SELECT type, COUNT(*) n FROM events %s GROUP BY type" % where, a)}
    meet = ev.get("meeting_booked", 0)
    return {"runs": runs, "queries": r["queries"], "credits": round(r["credits"], 2), "leads": leads, "emails": emails,
            "replies": ev.get("replied", 0), "meetings": meet,
            "cost_per_meeting": round(r["credits"] / meet, 2) if meet else None}


# ---------------------------------------------------------------- goals
def goal_progress(g):
    gid = g["goal_id"]
    qs = rows("SELECT query_id, agent_id, run_id, credits_est, created_at FROM queries WHERE goal_id=? ORDER BY created_at", (gid,))
    ids = [q["query_id"] for q in qs]
    out = {"outcomes": 0, "target": g["target"], "pct": 0, "credits": 0.0, "searches": len(qs), "leads": 0,
           "runs": len({q["run_id"] for q in qs if q["run_id"]}), "agents": sorted({q["agent_id"] for q in qs}),
           "cost_per_outcome": None, "timeline": []}
    if not ids:
        return out
    ph = ",".join("?" * len(ids))
    evs = rows("SELECT ts, type FROM events WHERE type=? AND query_id IN (%s) ORDER BY ts" % ph, [g["success_metric"]] + ids)
    out["outcomes"] = len(evs)
    out["credits"] = round(sum(q["credits_est"] or 0 for q in qs), 2)
    out["leads"] = one("SELECT COUNT(DISTINCT lead_id) n FROM entities WHERE query_id IN (%s)" % ph, ids)["n"]
    out["pct"] = min(100, round(100 * len(evs) / g["target"])) if g["target"] else 0
    out["cost_per_outcome"] = round(out["credits"] / len(evs), 2) if evs else None
    pts = [(q["created_at"], 0, q["credits_est"] or 0) for q in qs] + [(e["ts"], 1, 0) for e in evs]
    pts.sort()
    c = o = 0
    for ts, isout, cr in pts:
        c += cr
        o += isout
        out["timeline"].append({"ts": ts, "credits": round(c, 2), "outcomes": o})
    return out


def goal_view(g, full=False):
    p = goal_progress(g)
    if not full:
        p.pop("timeline")
    if g["target"] and p["outcomes"] >= g["target"]:
        g = dict(g, status="met")
    p["done"] = p["outcomes"]
    top = dict(g, progress=p, credits=p["credits"], cost_per_outcome=p["cost_per_outcome"], agents=p["agents"])
    top["latest_queries"] = query_rows("WHERE goal_id=?", (g["goal_id"],), 5)
    return top


# ---------------------------------------------------------------- chains (v2 roll-up)
USED = ("exported", "email_drafted", "email_sent")


def plain_what(q):
    t = (q.get("intent") or q.get("inferred_intent") or "").strip()
    if t:
        return t
    try:
        body = json.loads(q.get("request_json") or "{}")
    except ValueError:
        body = {}
    kind = {"company/search": "companies", "person/search": "people", "person/contact/enrich": "contact details",
            "job/search": "job listings"}.get(q["endpoint"], q["endpoint"])
    hs = humanize(body)
    return "Looked up %s%s" % (kind, " (" + "; ".join(hs[:3]) + ")" if hs else "")


def _chain_country(root_q, ents):
    try:
        body = json.loads(root_q.get("request_json") or "{}")
    except ValueError:
        body = {}
    cs = sorted(want for want in {iso(x) for f, o, v in leaf_conditions(body.get("filters")) if "country" in f.lower()
                                   for x in _lst(v)})
    if len(cs) == 1:
        return cs[0]
    if not cs:
        cnt = {}
        for e in ents:
            if e["country"]:
                cnt[iso(e["country"])] = cnt.get(iso(e["country"]), 0) + 1
        if cnt:
            top = max(cnt, key=cnt.get)
            if cnt[top] >= 0.8 * sum(cnt.values()):
                return top
    return None


def _fmt(x):
    return "{:,}".format(int(round(x))) if x >= 10 else ("%.1f" % x).rstrip("0").rstrip(".")




# ================================================================= V3: jobs, checkpoints, hits, maturity
import math, re as _re
SLUG = _re.compile(r"[a-z][a-z0-9_]{1,39}")

# fallback templates + few-shot examples for the drafting prompt. (name, event_type, trust, window_days, proof, is_success)
TEMPLATES = {
    "outbound-sales": {"title": "Outbound sales", "keywords": ("outreach", "outbound", "cold", "prospect", "sales", "meeting", "leads", "email"),
        "checkpoints": [("Named email found", "email_found", "judged", 1, "Payoff sees a named work email in the recorded search results", 0),
                        ("Added to outreach list", "exported", "verified", 3, "the lead shows up in the outreach tool or CRM", 0),
                        ("Email sent", "email_sent", "verified", 7, "the sent folder or outreach tool confirms the send", 0),
                        ("Reply received", "replied", "verified", 14, "the reply lands in the outreach inbox", 0),
                        ("Meeting booked", "meeting_booked", "verified", 30, "a calendar invite is created with the lead", 1)]},
    "recruiting": {"title": "Recruiting", "keywords": ("recruit", "hire", "hiring", "candidate", "talent", "engineer to hire", "interview"),
        "checkpoints": [("Candidate profile found", "results_returned", "judged", 1, "Payoff sees candidate profiles in the search results", 0),
                        ("Contacted", "email_sent", "verified", 7, "the ATS or inbox shows the message sent", 0),
                        ("Replied", "replied", "verified", 14, "the candidate reply reaches the recruiting inbox", 0),
                        ("Interview", "meeting_booked", "verified", 30, "an interview is scheduled in the calendar or ATS", 0),
                        ("Hired", "deal_won", "verified", 90, "the ATS marks the candidate as hired", 1)]},
    "ai-answer": {"title": "Cited answer", "keywords": ("answer", "cite", "citation", "rag", "question", "research", "summar", "chatbot"),
        "checkpoints": [("Result returned", "results_returned", "judged", 0, "Payoff sees non-empty results for the query", 0),
                        ("Result cited in answer", "cited", "judged", 0, "the answer text quotes or links the result", 0),
                        ("Answer accepted by user", "answer_accepted", "verified", 1, "the app records a thumbs-up or no follow-up correction", 1)]},
    "deal-sourcing": {"title": "Deal sourcing", "keywords": ("invest", "vc", "deal", "startup", "founder", "term sheet", "portfolio", "fund"),
        "checkpoints": [("Company found", "results_returned", "judged", 1, "Payoff sees the company in the search results", 0),
                        ("Added to pipeline", "exported", "verified", 7, "the company appears in the deal CRM", 0),
                        ("First call", "meeting_booked", "verified", 30, "a first call is on the calendar", 0),
                        ("Term sheet / invest", "deal_won", "verified", 120, "the CRM stage moves to term sheet or invested", 1)]},
}


def template_checkpoints(name):
    return [dict(name=n, event_type=e, trust=t, window_days=w, proof=p, is_success=bool(sx))
            for n, e, t, w, p, sx in TEMPLATES[name]["checkpoints"]]


def pick_template(task):
    t = (task or "").lower()
    best, score = "outbound-sales", 0
    for k, v in TEMPLATES.items():
        sc = sum(1 for w in v["keywords"] if w in t)
        if sc > score:
            best, score = k, sc
    return best


def slugify(x):
    x = _re.sub(r"[^a-z0-9]+", "_", str(x or "").strip().lower()).strip("_")[:40]
    return x if SLUG.fullmatch(x or "") else ""


def normalize_checkpoints(raw):
    """validate + clamp checkpoints from the drafting model or a human. Returns a list of 2..7 dicts or None if unusable."""
    if not isinstance(raw, list):
        return None
    out = []
    for r in raw[:7]:
        if not isinstance(r, dict):
            continue
        name = str(r.get("name") or "").strip()[:60]
        et = slugify(r.get("event_type")) or slugify(name)
        if not name or not et or et == "results_returned" and False:
            continue
        trust = r.get("trust") if r.get("trust") in TRUSTS else "judged"
        try:
            wd = max(0.0, min(365.0, float(r.get("window_days", 7))))
        except (TypeError, ValueError):
            wd = 7.0
        out.append(dict(name=name, event_type=et, trust=trust, window_days=wd,
                        proof=str(r.get("proof") or "").strip()[:200], is_success=bool(r.get("is_success"))))
    if len(out) < 2:
        return None
    flagged = [i for i, c in enumerate(out) if c["is_success"]]
    win = flagged[-1] if flagged else len(out) - 1
    for i, c in enumerate(out):
        c["is_success"] = i == win
    return out


def create_job(title, task="", checkpoints=None, template=None, target=1, owner="", simulated=0, drafted_by=None, goal_id=None,
               created_at=None):
    """create + lock a job (goals row) with its checkpoints. checkpoints=None -> template (default by keywords)."""
    title = str(title or "").strip()[:200]
    if not title:
        return None
    cps = normalize_checkpoints(checkpoints) if checkpoints else None
    if checkpoints and not cps:
        return None
    if not cps:
        template = template if template in TEMPLATES else pick_template(task or title)
        cps = template_checkpoints(template)
        drafted_by = drafted_by or "template"
    drafted_by = drafted_by or "human-edited"
    gid = goal_id or "g_" + os.urandom(4).hex()
    now = created_at or time.time()
    succ = next(c for c in cps if c["is_success"])
    with WLOCK:
        c = conn()
        c.execute("INSERT INTO goals(goal_id,title,success_metric,target,owner,status,created_at,task,locked_at,template,simulated,drafted_by)"
                  " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                  (gid, title, succ["event_type"], max(1, int(target or 1)), owner, "open", now, task or "", now, template,
                   1 if simulated else 0, drafted_by))
        for i, k in enumerate(cps):
            c.execute("INSERT INTO checkpoints VALUES(?,?,?,?,?,?,?,?,?,?)",
                      ("cp_" + os.urandom(4).hex(), gid, i + 1, k["name"], k["event_type"], k["trust"], k["window_days"],
                       1 if k["is_success"] else 0, 1.0, k["proof"]))
        c.commit()
        bump()
    return one("SELECT * FROM goals WHERE goal_id=?", (gid,))


def migrate_goals_v3():
    """legacy goals (pre-v3) become locked jobs on the outbound-sales template."""
    for g in rows("SELECT * FROM goals WHERE goal_id NOT IN (SELECT goal_id FROM checkpoints)"):
        cps = template_checkpoints("outbound-sales")
        with WLOCK:
            c = conn()
            for i, k in enumerate(cps):
                c.execute("INSERT INTO checkpoints VALUES(?,?,?,?,?,?,?,?,?,?)",
                          ("cp_" + os.urandom(4).hex(), g["goal_id"], i + 1, k["name"], k["event_type"], k["trust"],
                           k["window_days"], 1 if k["is_success"] else 0, 1.0, k["proof"]))
            c.execute("UPDATE goals SET template='outbound-sales', locked_at=COALESCE(locked_at,created_at), "
                      "task=COALESCE(task,title), drafted_by='template', success_metric='meeting_booked', target=MIN(target,10) "
                      "WHERE goal_id=?", (g["goal_id"],))
            c.commit()
            bump()


def job_checkpoints(gid):
    return rows("SELECT * FROM checkpoints WHERE goal_id=? ORDER BY ord", (gid,))


def wilson(k, n, z=1.2816):
    """Wilson score interval (default 80%) for k successes out of n."""
    if n <= 0:
        return 0.0, 1.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def segment_status(matured, successes):
    return "learning" if matured < 8 or successes < 3 else "confident"


# ---------------------------------------------------------------- hits
def _cp_matches(cp, ev, detail):
    cid = detail.get("checkpoint_id")
    if cid and cid != cp["checkpoint_id"]:
        return False
    if cp["event_type"] == ev["type"]:
        return True
    if ev["type"] == "custom":
        n = str(detail.get("checkpoint") or "").strip().lower()
        return bool(n) and n in (cp["name"].lower(), cp["checkpoint_id"].lower(), cp["event_type"])
    return False


def recompute_hits(goal_id=None, event_ids=None, query_ids=None):
    """Derive checkpoint hits from events (+ recorded results for results_returned). Idempotent.
    no args: full rebuild; goal_id: rebuild one job; event_ids/query_ids: incremental (INSERT OR REPLACE, deterministic hit ids)."""
    incremental = event_ids is not None or query_ids is not None
    cps = {}
    for c in rows("SELECT * FROM checkpoints" + (" WHERE goal_id=?" if goal_id else ""), (goal_id,) if goal_id else ()):
        cps.setdefault(c["goal_id"], []).append(c)
    if not cps:
        return 0
    qs = rows("SELECT query_id, root_query_id, goal_id, created_at, status_code, result_count, simulated FROM queries")
    root_goal = {}
    for q in qs:
        r = q["root_query_id"] or q["query_id"]
        if q["goal_id"] in cps:
            root_goal[r] = q["goal_id"]
    q_root = {q["query_id"]: (q["root_query_id"] or q["query_id"]) for q in qs}
    lead_roots = {}
    lf, la = "", ()
    if event_ids is not None and 0 < len(event_ids) <= 50:
        ls = [r["lead_id"] for r in rows("SELECT lead_id FROM events WHERE lead_id IS NOT NULL AND event_id IN (%s)" % ",".join("?" * len(event_ids)), tuple(event_ids))]
        lf, la = " WHERE e.lead_id IN (%s)" % ",".join("?" * len(ls)), tuple(ls)
    for r in rows("SELECT e.lead_id l, q.root_query_id r, MIN(q.created_at) t FROM entities e JOIN queries q ON q.query_id=e.query_id "
                  + lf + " GROUP BY e.lead_id, q.root_query_id", la):
        if r["r"] in root_goal:
            lead_roots.setdefault(r["l"], {})[r["r"]] = r["t"]
    qsim = {q["query_id"]: q["simulated"] for q in qs}
    out = {}

    gsim = {g["goal_id"]: g["simulated"] for g in rows("SELECT goal_id, simulated FROM goals")}

    def add(cp, root, lead, qid, share, ts, trust, ev_id, sim, evidence):
        if sim and not gsim.get(cp["goal_id"]):
            return  # real jobs only count real outcomes
        counted = 1 if trust != "self" and RANK[trust] >= RANK[cp["trust"]] else 0
        hid = hashlib.sha1(("%s|%s|%s|%s|%s" % (cp["checkpoint_id"], lead, qid, root, ev_id)).encode()).hexdigest()[:14]
        out[hid] = (hid, cp["goal_id"], cp["checkpoint_id"], lead, qid, root, share, ts, trust, evidence, sim, counted, ev_id)

    # event-based hits
    if query_ids is None or event_ids is not None:
        sql = "SELECT * FROM events WHERE type!='note'"
        args = ()
        if event_ids is not None:
            if not event_ids:
                evs = []
            else:
                evs = rows(sql + " AND event_id IN (%s)" % ",".join("?" * len(event_ids)), tuple(event_ids))
        else:
            evs = rows(sql)
        for ev in evs:
            try:
                d = json.loads(ev["detail_json"] or "{}")
            except ValueError:
                d = {}
            d = d if isinstance(d, dict) else {}
            for gid, cl in cps.items():
                for cp in cl:
                    if cp["event_type"] == "results_returned" or not _cp_matches(cp, ev, d):
                        continue
                    cand = []
                    if ev["lead_id"]:
                        cand = [r for r, t in lead_roots.get(ev["lead_id"], {}).items() if root_goal.get(r) == gid and t <= ev["ts"] + 5]
                    if not cand and ev["query_id"] and root_goal.get(q_root.get(ev["query_id"])) == gid:
                        cand = [q_root[ev["query_id"]]]
                    for r in cand:
                        sim = 1 if ev["simulated"] or qsim.get(ev["query_id"]) else 0
                        add(cp, r, ev["lead_id"], ev["query_id"], 1.0 / len(cand), ev["ts"], ev["trust"] or "self",
                            ev["event_id"], sim, str(d.get("evidence") or d.get("email") or "")[:300])
    # derived hits: results returned
    for q in qs:
        if query_ids is not None and q["query_id"] not in query_ids:
            continue
        if (q["status_code"] or 200) >= 400 or not (q["result_count"] or 0):
            continue
        r = q["root_query_id"] or q["query_id"]
        gid = root_goal.get(r)
        for cp in cps.get(gid, []):
            if cp["event_type"] == "results_returned":
                add(cp, r, None, q["query_id"], 1.0, q["created_at"], "judged", "q:" + q["query_id"], q["simulated"] or 0, "search returned results")
    # monotonic steps: reaching a later checkpoint for a lead implies the earlier ones
    ordof = {c["checkpoint_id"]: c["ord"] for cl in cps.values() for c in cl}
    byk = {}
    for h in list(out.values()):
        if h[3]:
            byk.setdefault((h[1], h[3], h[5]), []).append(h)
    for (gid, lead, root), hs in byk.items():
        top = max(hs, key=lambda h: ordof.get(h[2], 0))
        have = {h[2] for h in hs}
        for cp in cps.get(gid, []):
            if cp["ord"] < ordof.get(top[2], 0) and cp["checkpoint_id"] not in have:
                hid = hashlib.sha1(("inh|%s|%s|%s|%s" % (cp["checkpoint_id"], lead, root, top[0])).encode()).hexdigest()[:14]
                tr = top[8] if RANK[top[8]] <= RANK[cp["trust"]] else cp["trust"]
                out[hid] = (hid, gid, cp["checkpoint_id"], lead, top[4], root, top[6], top[7], tr, "implied by a later step", top[10],
                            1 if tr != "self" and RANK[tr] >= RANK[cp["trust"]] and top[11] else 0, "inh:" + top[0])
    with WLOCK:
        c = conn()
        if not incremental:
            if goal_id:
                c.execute("DELETE FROM checkpoint_hits WHERE goal_id=?", (goal_id,))
            else:
                c.execute("DELETE FROM checkpoint_hits")
        c.executemany("INSERT OR REPLACE INTO checkpoint_hits(hit_id,goal_id,checkpoint_id,lead_id,query_id,root_query_id,share,ts,trust,"
                      "evidence,simulated,counted,event_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", list(out.values()))
        c.commit()
        bump()
    return len(out)


# ---------------------------------------------------------------- chain model (v3)
_MC = {}


def _day_age(now, ts):
    return (now - ts) / DAY


def model(now=None):
    key = (hist(), now)
    hit = _MC.get(key)
    if hit and hit[0] == _GEN[0] and time.time() - hit[1] < 10 and now is None:
        return hit[2]
    m = _compute_model(now or time.time())
    if now is None:
        _MC[key] = (_GEN[0], time.time(), m)
    return m


def _compute_model(now, root=None, detail=False):
    sq = "" if hist() else " AND q.simulated=0"
    rootw = " AND q.root_query_id=?" if root else ""
    ra = (root,) if root else ()
    qs = rows("SELECT * FROM queries q WHERE 1=1 %s%s ORDER BY created_at" % (sq, rootw), ra)
    by_root = {}
    for q in qs:
        by_root.setdefault(q["root_query_id"] or q["query_id"], []).append(q)
    names = {a["agent_id"]: a["display_name"] or a["agent_id"] for a in rows("SELECT * FROM agents")}
    found, emails, ctry = {}, {}, {}
    for r in rows("SELECT q.root_query_id r, e.kind k, COUNT(DISTINCT e.lead_id) n FROM entities e JOIN queries q ON q.query_id=e.query_id "
                  "WHERE 1=1 %s%s GROUP BY 1,2" % (sq, rootw), ra):
        found.setdefault(r["r"], {})[r["k"]] = r["n"]
    for r in rows("SELECT q.root_query_id r, COUNT(DISTINCT e.email) n FROM entities e JOIN queries q ON q.query_id=e.query_id "
                  "WHERE e.email!='' %s%s GROUP BY 1" % (sq, rootw), ra):
        emails[r["r"]] = r["n"]
    for r in rows("SELECT q.root_query_id r, e.country c, COUNT(*) n FROM entities e JOIN queries q ON q.query_id=e.query_id "
                  "WHERE e.country!='' %s%s GROUP BY 1,2" % (sq, rootw), ra):
        ctry.setdefault(r["r"], []).append({"country": r["c"], "n": r["n"]})
    esq = "" if hist() else " AND e.simulated=0"
    cnt, simout = {}, {}
    for r in rows("SELECT q.root_query_id r, e.type t, e.simulated s, COUNT(*) n FROM events e JOIN queries q ON q.query_id=e.query_id "
                  "WHERE 1=1 %s%s%s GROUP BY 1,2,3" % (sq, esq, rootw), ra):
        cnt.setdefault(r["r"], {})
        cnt[r["r"]][r["t"]] = cnt[r["r"]].get(r["t"], 0) + r["n"]
        if r["s"] and r["t"] in ("replied", "meeting_booked", "deal_won", "exported", "email_drafted", "email_sent"):
            simout[r["r"]] = True
    # lead-only events (no query_id): credit to the first chain that returned the lead
    lonly = rows("SELECT e.type t, e.simulated s, e.lead_id l FROM events e WHERE e.query_id IS NULL AND e.lead_id IS NOT NULL%s" % esq)
    if lonly:
        lr = {}
        for r in rows("SELECT e.lead_id l, q.root_query_id r FROM entities e JOIN queries q ON q.query_id=e.query_id WHERE 1=1 %s "
                      "ORDER BY q.created_at DESC" % sq):
            lr[r["l"]] = r["r"]
        for e in lonly:
            r = lr.get(e["l"])
            if r and (not root or r == root):
                cnt.setdefault(r, {})
                cnt[r][e["t"]] = cnt[r].get(e["t"], 0) + 1
    hsq = "" if hist() else " WHERE simulated=0"
    hits = {}
    for h in rows("SELECT * FROM checkpoint_hits" + hsq):
        if root and h["root_query_id"] != root:
            continue
        hits.setdefault(h["root_query_id"], {}).setdefault(h["checkpoint_id"], []).append(h)
    cps = {}
    for c in rows("SELECT * FROM checkpoints ORDER BY goal_id, ord"):
        cps.setdefault(c["goal_id"], []).append(c)
    gl = {g["goal_id"]: g for g in rows("SELECT * FROM goals")}
    chains = []
    for r, steps in by_root.items():
        rq = next((q for q in steps if q["query_id"] == r), steps[0])
        gid = next((s["goal_id"] for s in steps if s["goal_id"]), None)
        g = gl.get(gid)
        cl = cps.get(gid, []) if g else []
        started = steps[0]["created_at"]
        cn = cnt.get(r, {})
        credits = round(sum(q["credits_est"] or 0 for q in steps), 2)
        fd = found.get(r, {})
        used = sum(cn.get(t, 0) for t in USED)
        replies, meetings = cn.get("replied", 0), cn.get("meeting_booked", 0)
        total_res = sum(q["result_count"] or 0 for q in steps)
        refused = all((q["status_code"] or 200) >= 400 for q in steps)
        n_em = emails.get(r, 0)
        try:
            tr = json.loads(rq.get("trace_json") or "{}")
        except ValueError:
            tr = {}
        explore = any('"explore"' in (q.get("trace_json") or "") for q in steps)
        # checkpoint state
        cpst, succ_w, succ_any = [], 0.0, False
        best_mid = False
        succ_cp = next((c for c in cl if c["is_success"]), None)
        for c in cl:
            hs = hits.get(r, {}).get(c["checkpoint_id"], [])
            counted = [h for h in hs if h["counted"]]
            first = min((h["ts"] for h in (counted or hs)), default=None)
            deadline = started + c["window_days"] * DAY + GRACE
            reached = bool(hs)
            st = {"checkpoint_id": c["checkpoint_id"], "name": c["name"], "trust": max((h["trust"] for h in hs), key=lambda t: RANK[t]) if hs else c["trust"],
                  "required_trust": c["trust"], "proof": c["proof"], "reached": reached, "counted": bool(counted),
                  "hits": len(hs), "credit": round(sum(h["share"] for h in counted), 3), "first_hit_ts": first, "day_reached": int(max(0, (first - started)) // DAY) if first else None,
                  "waiting": (not reached) and now < deadline, "missed": (not reached) and now >= deadline,
                  "is_success": bool(c["is_success"])}
            cpst.append(st)
            if c["is_success"]:
                succ_w = sum(h["share"] for h in counted)
                succ_any = bool(hs)
            elif counted and c["ord"] > 1:
                best_mid = True
        wd = succ_cp["window_days"] if succ_cp else None
        closes = started + wd * DAY if wd is not None else None
        open_ = closes is not None and now < closes
        maturity = {"status": "none" if closes is None else ("open" if open_ else "closed"), "window_closes_at": closes,
                    "window_days": wd, "days_left": int(math.ceil((closes - now) / DAY)) if open_ else 0 if closes is not None else None}
        sname = succ_cp["name"] if succ_cp else "success"
        if refused or total_res == 0:
            v, why = "Wasted", ("The request was refused." if refused else "The searches returned nothing.")
        elif gid == "exploration":
            v, why = "Exploring", "A test search that tries a new kind of lookup, so it has no job of its own."
        elif not g:
            v, why = "No job", "Not attached to a job yet, so Payoff can't judge whether it paid off."
        elif succ_w > 0:
            v = "Paid off"
            why = "Reached '%s' %s time%s for %s credits." % (sname, _fmt(succ_w), "" if succ_w == 1 else "s", _fmt(credits))
        elif open_:
            if best_mid:
                v, why = "On track", "Past the first checkpoint; '%s' can still happen for %d more day%s." % (sname, maturity["days_left"], "" if maturity["days_left"] == 1 else "s")
            else:
                v, why = "Maturing", "Waiting for '%s' (%d day%s left in the window)." % (sname, maturity["days_left"], "" if maturity["days_left"] == 1 else "s")
        else:
            v, why = "Didn't pay off", "The %d-day window closed without a counted '%s'." % (wd, sname)
        step_list = []
        for q in steps:
            d = {"query_id": q["query_id"], "agent": names.get(q["agent_id"], q["agent_id"]), "what": plain_what(q),
                 "found": q["result_count"] or 0, "credits": round(q["credits_est"] or 0, 2), "endpoint": q["endpoint"],
                 "created_at": q["created_at"], "simulated": bool(q.get("simulated"))}
            step_list.append(d)
        # country
        cs = ctry.get(r, [])
        country = None
        try:
            body = json.loads(rq.get("request_json") or "{}")
        except ValueError:
            body = {}
        want = sorted({iso(x) for f, o, vv in leaf_conditions(body.get("filters")) if "country" in f.lower() for x in _lst(vv)})
        if len(want) == 1:
            country = want[0]
        elif not want and cs:
            tot = sum(x["n"] for x in cs)
            top = max(cs, key=lambda x: x["n"])
            if top["n"] >= 0.8 * tot:
                country = iso(top["country"])
        eps = [q["endpoint"] for q in steps]
        pat = " > ".join({"company/search": "companies", "person/search": "people", "person/contact/enrich": "contacts",
                          "job/search": "hiring signals"}.get(e, e) for e in eps)
        c_ = {"root_query_id": r, "title": plain_what(rq), "goal_id": gid, "job_id": gid, "job_title": g["title"] if g else None,
              "agents": sorted({names.get(q["agent_id"], q["agent_id"]) for q in steps}), "agent_id": rq["agent_id"],
              "steps": step_list, "credits": credits,
              "found": {"companies": fd.get("company", 0), "people": fd.get("person", 0), "emails": n_em},
              "used": used, "replies": replies, "meetings": meetings, "results": total_res,
              "simulated_outcomes": bool(simout.get(r)), "simulated": bool(rq.get("simulated")),
              "verdict": v, "verdict_reason": why, "maturity": maturity, "checkpoints": cpst,
              "success_weight": round(succ_w, 3), "success_reached_any": succ_any,
              "cost_per_email": round(credits / n_em, 2) if n_em else None,
              "cost_per_meeting": round(credits / meetings, 2) if meetings else None,
              "cost_per_success": round(credits / succ_w, 2) if succ_w else None,
              "credits_note": next((q["credits_note"] for q in steps if q.get("credits_note")), None),
              "started_at": started, "country": country, "industry": tr.get("industry"), "pattern": pat,
              "explore": explore, "intent_source": rq.get("intent_source")}
        chains.append(c_)
    chains.sort(key=lambda c: -c["started_at"])
    return {"chains": chains, "now": now, "jobs": gl, "cps": cps}


def sim_share(chains):
    if not chains:
        return 0.0
    return round(sum(1 for c in chains if c["simulated"]) / len(chains), 3)


def build_chains(goal=None, root=None, detail=False):
    """goal: job id | 'none' | None. root: single root_query_id (adds entities + events)."""
    if root:
        chains = _compute_model(time.time(), root=root)["chains"]
    else:
        chains = model()["chains"]
    if goal:
        chains = [c for c in chains if (c["goal_id"] is None if goal == "none" else c["goal_id"] == goal)]
    chains = [dict(c) for c in chains]
    if detail:
        for c in chains:
            qids = [s["query_id"] for s in c["steps"]]
            ph = ",".join("?" * len(qids))
            ents = {}
            for e in rows("SELECT * FROM entities WHERE query_id IN (%s)" % ph, qids):
                ents.setdefault(e["query_id"], []).append(e)
            for s in c["steps"]:
                s["entities"] = ents.get(s["query_id"], [])[:50]
            leads = {e["lead_id"] for es in ents.values() for e in es}
            ev = rows("SELECT * FROM events WHERE query_id IN (%s) ORDER BY ts" % ph, qids)
            ev = [e for e in ev if hist() or not e["simulated"]]
            if len(leads) and len(leads) < 900:
                ph2 = ",".join("?" * len(leads))
                ev += rows("SELECT * FROM events WHERE query_id IS NULL AND lead_id IN (%s) ORDER BY ts" % ph2, list(leads))
            for e in ev:
                e["detail"] = json.loads(e.pop("detail_json") or "{}")
            c["events"] = sorted(ev, key=lambda e: e["ts"])[:500]
    return chains


# ---------------------------------------------------------------- jobs
def _job_chains(gid, chains=None):
    return [c for c in (chains if chains is not None else model()["chains"]) if c["goal_id"] == gid]


def _job_agents(cs):
    n = {}
    for c in cs:
        for a in c["agents"]:
            n[a] = n.get(a, 0) + len(c["steps"])
    return [{"name": a, "searches": k} for a, k in sorted(n.items(), key=lambda x: -x[1])]


def job_view(g, mod=None):
    mod = mod or model()
    gid = g["goal_id"]
    cl = mod["cps"].get(gid, [])
    cs = _job_chains(gid, mod["chains"])
    cps = []
    for c in cl:
        st = [x for ch in cs for x in ch["checkpoints"] if x["checkpoint_id"] == c["checkpoint_id"]]
        cps.append({"checkpoint_id": c["checkpoint_id"], "ord": c["ord"], "name": c["name"], "event_type": c["event_type"],
                    "trust": c["trust"], "proof": c["proof"], "window_days": c["window_days"], "is_success": bool(c["is_success"]),
                    "reached": sum(1 for x in st if x["reached"]), "counted": sum(1 for x in st if x["counted"]),
                    "waiting": sum(1 for x in st if x["waiting"]), "missed": sum(1 for x in st if x["missed"]),
                    "credited": round(sum(x.get("credit", 0) for x in st), 2)})
    credits = round(sum(c["credits"] for c in cs), 2)
    succ = round(sum(c["success_weight"] for c in cs), 2)
    maturing = round(sum(c["credits"] for c in cs if c["maturity"]["status"] == "open"), 2)
    return {"goal_id": gid, "job_id": gid, "title": g["title"], "task": g["task"] or g["title"], "template": g["template"],
            "drafted_by": g["drafted_by"], "locked_at": g["locked_at"], "status": "met" if (g["target"] and succ >= g["target"]) else "open", "created_at": g["created_at"],
            "credits": credits, "searches": sum(len(c["steps"]) for c in cs), "chains": len(cs), "checkpoints": cps,
            "success": {"reached": succ, "target": g["target"]},
            "credits_per_success": round(credits_matured_sum(cs) / succ_matured(cs), 2) if succ_matured(cs) else None,
            "credits_per_success_all": round(credits / succ, 2) if succ else None,
            "maturing_credits": maturing, "simulated": bool(g["simulated"]), "simulated_share": sim_share(cs),
            "agents": _job_agents(cs), "last_activity": max([st["created_at"] for c in cs for st in c["steps"]] or [0]) or None}


def credits_matured_sum(cs):
    return sum(c["credits"] for c in cs if c["maturity"]["status"] == "closed")


def succ_matured(cs):
    return sum(c["success_weight"] for c in cs if c["maturity"]["status"] == "closed")


def jobs_list():
    mod = model()
    gs = [g for g in rows("SELECT * FROM goals ORDER BY created_at DESC") if hist() or not g["simulated"]]
    return [job_view(g, mod) for g in gs]


def _curve_stats(cs, cp_ord_from_end=1, day_max=None):
    pass


def cohorts(gid):
    mod = model()
    now = mod["now"]
    cl = mod["cps"].get(gid, [])
    if not cl:
        return []
    succ = next((c for c in cl if c["is_success"]), cl[-1])
    prev = cl[-2] if len(cl) > 1 else cl[-1]
    W = int(succ["window_days"])
    by_week = {}
    for c in _job_chains(gid, mod["chains"]):
        wk = week_start(c["started_at"])
        by_week.setdefault(wk, []).append(c)
    out = []
    for wk in sorted(by_week):
        cs = by_week[wk]
        ages = sorted((now - c["started_at"]) / DAY for c in cs)
        med = ages[len(ages) // 2]
        dmax = int(min(W, math.floor(med)))
        curve = []
        for d in range(0, dmax + 1):
            obs = [c for c in cs if (now - c["started_at"]) / DAY >= d]
            if not obs:
                break
            def reached(c, cid):
                st = next((x for x in c["checkpoints"] if x["checkpoint_id"] == cid), None)
                return 1 if st and st["counted"] and st["day_reached"] is not None and st["day_reached"] <= d else 0
            curve.append({"day": d, "pct_reached_success": round(100.0 * sum(min(1, c["success_weight"]) if (reached(c, succ["checkpoint_id"])) else 0 for c in obs) / len(obs), 2),
                          "pct_reached_first_reply_or_2nd_last": round(100.0 * sum(reached(c, prev["checkpoint_id"]) for c in obs) / len(obs), 2),
                          "n": len(obs)})
        closed = all(c["maturity"]["status"] == "closed" for c in cs)
        final = round(100.0 * sum(min(1, c["success_weight"]) for c in cs) / len(cs), 2) if closed else None
        out.append({"week_start": wk, "searches": len(cs), "credits": round(sum(c["credits"] for c in cs), 2),
                    "days_observed": dmax, "curve": curve, "final_pct": final,
                    "successes": round(sum(c["success_weight"] for c in cs), 2)})
    return out


def week_start(ts):
    t = time.gmtime(ts)
    d = ts - (t.tm_wday * DAY + t.tm_hour * 3600 + t.tm_min * 60 + t.tm_sec)
    return time.strftime("%Y-%m-%d", time.gmtime(d))


# ---------------------------------------------------------------- trend
def _success_curves(chains):
    """per job: F(d) = share of matured chains whose counted success arrived by day d."""
    by = {}
    for c in chains:
        if c["maturity"]["status"] == "closed":
            by.setdefault(c["goal_id"], []).append(c)
    F = {}
    for gid, cs in by.items():
        W = int(cs[0]["maturity"]["window_days"] or 0)
        arr = [0.0] * (W + 2)
        for c in cs:
            st = next((x for x in c["checkpoints"] if x["is_success"]), None)
            if st and st["counted"] and st["day_reached"] is not None and c["success_weight"] > 0:
                arr[min(W + 1, st["day_reached"])] += min(1, c["success_weight"])
        cum, tot = [], 0.0
        for v in arr:
            tot += v
            cum.append(tot / len(cs))
        F[gid] = (cum, W)
    return F


def trend():
    mod = model()
    now = mod["now"]
    chains = [c for c in mod["chains"] if c["goal_id"]]
    allc = mod["chains"]
    if not allc:
        return {"weeks": [], "learning_applied_week": None, "simulated_share": 0.0}
    F = _success_curves(chains)
    wk = {}
    for c in allc:
        wk.setdefault(week_start(c["started_at"]), []).append(c)
    lo, hi = min(wk), max(wk)
    weeks, cur = [], lo
    import datetime as _dt
    d0 = _dt.date.fromisoformat(lo)
    while d0.isoformat() <= hi:
        key = d0.isoformat()
        cs = wk.get(key, [])
        jc = [c for c in cs if c["goal_id"]]
        credits = round(sum(c["credits"] for c in cs), 2)
        succ = round(sum(c["success_weight"] for c in cs), 2)
        closed = [c for c in jc if c["maturity"]["status"] == "closed"]
        pct = round(len(closed) / len(jc), 3) if jc else 1.0
        mature = bool(jc) and len(closed) == len(jc) or not jc
        proj = None
        if jc and not mature:
            exp_now = exp_final = 0.0
            for c in jc:
                f = F.get(c["goal_id"])
                if not f:
                    continue
                cum, W = f
                age = int(min(W, max(0, (now - c["started_at"]) // DAY)))
                exp_now += cum[age] if c["maturity"]["status"] == "open" else cum[W + 1]
                exp_final += cum[W + 1]
            if exp_final:
                so_far = sum(min(1, c["success_weight"]) for c in jc)
                if exp_now >= 1.5:
                    proj = so_far * exp_final / exp_now
                    meth = "ratio of this cohort's progress to mature cohorts' curves"
                else:
                    proj = max(so_far, exp_final)
                    meth = "mature cohorts' average"
                proj = round(max(proj, so_far), 2)
        w = {"week_start": key, "credits": credits, "searches": sum(len(c["steps"]) for c in cs), "chains": len(cs), "successes": succ,
             "credits_per_success": round(credits / succ, 2) if succ else None, "mature": mature, "pct_mature": pct,
             "projected_successes": proj, "projected_credits_per_success": round(credits / proj, 2) if proj else None,
             "simulated_share": sim_share(cs)}
        if proj is not None:
            w["projection_note"] = "projection from mature cohorts, not a result"
        weeks.append(w)
        d0 += _dt.timedelta(days=7)
    lw = (one("SELECT v FROM meta WHERE k='learning_applied_ts'") or {}).get("v")
    return {"weeks": weeks, "learning_applied_week": week_start(float(lw)) if lw else None, "simulated_share": sim_share(allc)}


# ---------------------------------------------------------------- learned
HOW_IT_LEARNS = ("Payoff only looks at searches whose waiting window has closed, so a search that is still maturing never counts against anything. "
                 "For each kind of search (country, industry, agent, search pattern) it counts how many matured searches reached the job's success "
                 "checkpoint, and puts an 80% confidence interval around that rate. A segment stays 'learning' until it has at least 8 matured searches "
                 "and 3 successes; only confident segments produce a recommendation. About 5% of searches are deliberately tried differently "
                 "(exploration) so Payoff can compare fairly and notice if something new works better.")


def _seg_label(dim, v):
    if dim == "country":
        return {"GBR": "the UK", "USA": "the US", "ARE": "the UAE"}.get(v, country_name(v))
    return v


def learned(job=None):
    mod = model()
    chains = [c for c in mod["chains"] if c["goal_id"] and c["maturity"]["status"] == "closed" and c["results"] > 0]
    if job:
        chains = [c for c in chains if c["goal_id"] == job]
    segs = {}
    for c in chains:
        for dim, val in (("country", c["country"]), ("industry", c["industry"]),
                         ("agent", (c["agents"] or [None])[0]), ("search pattern", c["pattern"])):
            if val:
                s = segs.setdefault((c["goal_id"], dim, val), {"n": 0, "succ": 0.0, "credits": 0.0, "weight": 0.0})
                s["n"] += 1
                s["succ"] += min(1, c["success_weight"])
                s["weight"] += c["success_weight"]
                s["credits"] += c["credits"]
    out = []
    for (gid, dim, val), s in segs.items():
        lo, hi = wilson(s["succ"], s["n"])
        g = mod["jobs"].get(gid)
        scp = next((x for x in mod["cps"].get(gid, []) if x["is_success"]), None)
        out.append({"job_id": gid, "job_title": g["title"] if g else None, "dimension": dim, "value": val, "label": _seg_label(dim, val),
                    "searches_matured": s["n"], "successes": round(s["succ"], 2), "success_rate": round(s["succ"] / s["n"], 4),
                    "credits": round(s["credits"], 2), "credits_per_success": round(s["credits"] / s["weight"], 2) if s["weight"] else None,
                    "ci_low": round(lo, 4), "ci_high": round(hi, 4), "status": segment_status(s["n"], s["succ"]), "recommendation": None,
                    "success_name": scp["name"] if scp else "success", "_rpc": (s["weight"] / s["credits"]) if s["credits"] else 0})
    # recommendations: only between confident segments of the same job + dimension
    groups = {}
    for x in out:
        if x["status"] == "confident":
            groups.setdefault((x["job_id"], x["dimension"]), []).append(x)
    for lst in groups.values():
        if len(lst) < 2:
            continue
        lst.sort(key=lambda x: -x["_rpc"])
        best, worst = lst[0], lst[-1]
        if worst["_rpc"] > 0 and best["_rpc"] / worst["_rpc"] >= 1.5:
            ratio = best["_rpc"] / worst["_rpc"]
            unit = best["success_name"].lower()
            best["recommendation"] = "Put more budget on %s: %.1f× more '%s' per credit than %s." % (best["label"], ratio, unit, worst["label"])
            worst["recommendation"] = "Shift budget from %s to %s: %.1f× more '%s' per credit." % (worst["label"], best["label"], ratio, unit)
    for x in out:
        x.pop("_rpc")
    out.sort(key=lambda x: (x["status"] != "confident", -x["success_rate"]))
    allc = [c for c in mod["chains"] if (not job or c["goal_id"] == job)]
    expl = round(sum(1 for c in allc if c["explore"]) / len(allc), 3) if allc else 0.0
    return {"segments": out, "confident": sum(1 for x in out if x["status"] == "confident"),
            "learning": sum(1 for x in out if x["status"] == "learning"), "exploration_share": expl,
            "how_it_learns": HOW_IT_LEARNS, "simulated_share": sim_share(mod["chains"])}


# ---------------------------------------------------------------- summary
def summary():
    mod = model()
    chains = mod["chains"]
    credits = sum(c["credits"] for c in chains)
    searches = one("SELECT COUNT(*) n FROM queries WHERE 1=1" + simw())["n"]
    emails = one("SELECT COUNT(DISTINCT e.email) n FROM entities e JOIN queries q ON q.query_id=e.query_id WHERE e.email!=''" + simw("q"))["n"]
    used = sum(c["used"] for c in chains)
    replies = sum(c["replies"] for c in chains)
    meetings = sum(c["meetings"] for c in chains)
    wasted = round(sum(c["credits"] for c in chains if c["verdict"] == "Wasted"), 2)
    judged = [c for c in chains if c["goal_id"]]
    maturing = round(sum(c["credits"] for c in judged if c["maturity"]["status"] == "open"), 2)
    matured = [c for c in judged if c["maturity"]["status"] == "closed"]
    m_credits = round(sum(c["credits"] for c in matured), 2)
    m_succ = round(sum(c["success_weight"] for c in matured), 2)
    succ_total = round(sum(c["success_weight"] for c in judged), 2)
    cps_m = round(m_credits / m_succ, 1) if m_succ else None
    head = "Of %s credits, %s are on searches still inside their waiting window" % (_fmt(credits), _fmt(maturing))
    if cps_m:
        head += "; on matured searches, a success cost about %s credits (%s credits, %s successes)." % (_fmt(cps_m), _fmt(m_credits), _fmt(m_succ))
    elif matured:
        head += "; %s credits are on matured searches, which have not produced a counted success yet." % _fmt(m_credits)
    else:
        head += "; no search has finished its waiting window yet."
    ek = one("SELECT COUNT(*) n FROM events WHERE simulated=0 AND type='meeting_booked'")["n"]
    if ek:
        head += " %d real meeting%s booked." % (ek, "" if ek == 1 else "s")
    good = sorted([c for c in chains if c["found"]["emails"] >= 5 and c["cost_per_email"]], key=lambda c: c["cost_per_email"])[:5]
    bad = sorted([c for c in chains if c["credits"] >= 5],
                 key=lambda c: (c["found"]["emails"] / c["credits"], -c["credits"]))[:5]
    unassigned = one("SELECT COUNT(*) n FROM queries WHERE goal_id IS NULL AND status_code<400" + simw())["n"]
    by_goal = []
    for gl in rows("SELECT * FROM goals ORDER BY created_at"):
        if not hist() and gl["simulated"]:
            continue
        cs = [c for c in chains if c["goal_id"] == gl["goal_id"]]
        by_goal.append({"goal_id": gl["goal_id"], "title": gl["title"], "credits": round(sum(c["credits"] for c in cs), 2),
                        "emails": sum(c["found"]["emails"] for c in cs), "used": sum(c["used"] for c in cs),
                        "replies": sum(c["replies"] for c in cs), "meetings": sum(c["meetings"] for c in cs),
                        "target": gl["target"], "metric": gl["success_metric"], "done": round(sum(c["success_weight"] for c in cs), 2),
                        "simulated": bool(gl["simulated"])})
    return {"headline": head, "credits_label": "estimated credits",
            "credits_note": (one("SELECT credits_note n FROM queries WHERE credits_note IS NOT NULL LIMIT 1") or {}).get("n"),
            "credits_spent": round(credits, 2), "searches": searches, "chains": len(chains), "emails_found": emails, "used": used,
            "replies": replies, "meetings": meetings, "wasted_credits": wasted, "unassigned_count": unassigned,
            "maturing_credits": maturing, "matured_credits": m_credits, "successes": succ_total, "matured_successes": m_succ,
            "credits_per_success_matured": cps_m, "simulated_share": sim_share(chains), "history": hist(),
            "best": [dict(c) for c in good], "worst": [dict(c) for c in bad], "by_goal": by_goal}
