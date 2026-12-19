#!/usr/bin/env python3
"""Payoff (formerly Yield) server: replay/live gateway for Crustdata + ledger APIs + SSE + ask. Python 3.10 stdlib only."""
import glob, hmac, json, os, queue, random, re, secrets, subprocess, sys, tempfile, threading, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

os.umask(0o077)
import ledger as L

HERE = L.HERE
VAR = L.VAR
STATIC = os.path.join(HERE, "static")
KEYS_FILE = os.path.join(VAR, "agent_keys.json")
CODE_FILE = os.path.join(VAR, "access_code.txt")
SESS_FILE = os.path.join(VAR, "sessions.json")
LIVE_KEY_FILE = os.path.expanduser("~/.config/orgcomputers/crustdata_keys.txt")
REC_ROOT = "/home/azureuser/assistant/workspace/conversations/C0CNE086Q5U_1797660393.880459/out"
MAX_BODY = 1024 * 1024
PORT = int(os.environ.get("YIELD_PORT") or 8840)
ENDPOINTS = ("company/search", "person/search", "person/contact/enrich", "job/search")
SEARCH_WORDS = re.compile(r"[a-z0-9]{3,}")


def mode():
    return "live" if os.path.exists(LIVE_KEY_FILE) else "replay"


# ================================================================= replay index
class Index:
    def __init__(self):
        self.ready = False
        self.companies = []       # dicts with _text
        self.people = {}          # person_id -> trimmed profile
        self.people_by_co = {}    # company id -> [person]
        self.contacts = {}        # url -> contact obj
        self.jobs = []
        self.person_by_url = {}
        self.emails = set()

    def load(self):
        files = glob.glob(REC_ROOT + "/lanes/*_raw.jsonl") + glob.glob(REC_ROOT + "/*_raw.jsonl")
        files = sorted(f for f in files if not any(x in os.path.basename(f) for x in ("jobhunt", "startups", "avoca", "test")))
        seen_co, seen_job = set(), set()
        for f in files:
            try:
                fh = open(f, "r", encoding="utf-8")
            except OSError:
                continue
            with fh:
                for line in fh:
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    c = d.get("company")
                    if isinstance(c, dict):
                        cid = c.get("crustdata_company_id")
                        if cid not in seen_co:
                            seen_co.add(cid)
                            b = c.get("basic_info") or {}
                            c["_text"] = " ".join(str(x) for x in (b.get("name"), b.get("description"), b.get("company_type"),
                                                                    (c.get("locations") or {}).get("headquarters")) if x).lower()
                            self.companies.append(c)
                    for p in d.get("people") or []:
                        pid = p.get("crustdata_person_id")
                        if pid in self.people:
                            continue
                        tp = {k: p.get(k) for k in ("crustdata_person_id", "metadata", "basic_profile", "contact", "social_handles")}
                        cur = ((p.get("experience") or {}).get("employment_details") or {}).get("current") or []
                        tp["experience"] = {"employment_details": {"current": cur}}
                        self.people[pid] = tp
                        url = ((tp.get("social_handles") or {}).get("professional_network_identifier") or {}).get("profile_url")
                        if url:
                            self.person_by_url[url.lower()] = tp
                        for e in cur:
                            if e.get("crustdata_company_id") is not None:
                                self.people_by_co.setdefault(e["crustdata_company_id"], []).append(tp)
                    for ct in d.get("contacts") or []:
                        u = (ct.get("matched_on") or "").lower()
                        if u and u not in self.contacts:
                            self.contacts[u] = ct
                            for m in ct.get("matches") or []:
                                for be in (((m.get("person_data") or {}).get("contact") or {}).get("business_emails") or []):
                                    if be.get("email"):
                                        self.emails.add(be["email"].lower())
                    for j in d.get("jobs") or []:
                        jid = j.get("crustdata_job_id")
                        if jid in seen_job:
                            continue
                        seen_job.add(jid)
                        desc = (j.get("content") or {}).get("description")
                        if desc:
                            j["content"]["description"] = desc[:500]
                        self.jobs.append(j)
        self.ready = True

    # -- lookups
    def person_info(self, url):
        p = self.person_by_url.get((url or "").lower())
        if not p:
            return None
        cur = (((p.get("experience") or {}).get("employment_details") or {}).get("current") or [{}])[0]
        bp = p.get("basic_profile") or {}
        return (bp.get("name") or "", cur.get("name") or "", L.host_of(cur.get("company_website")),
                bp.get("current_title") or "", (bp.get("location") or {}).get("country") or "")

    def counts(self):
        return {"recorded_companies": len(self.companies), "recorded_people": len(self.people),
                "recorded_emails": len(self.emails)}


iso = L.iso


def want_countries(conds):
    s = set()
    for f, op, val in conds:
        if "country" in f.lower() and val is not None:
            for x in (val if isinstance(val, list) else [val]):
                s.add(iso(x))
    return s


def _text_terms(body, conds, skip=("title", "country", "company_id")):
    terms = []
    s = body.get("search")
    q = (s.get("query") if isinstance(s, dict) else None) or body.get("query")
    if q:
        terms += SEARCH_WORDS.findall(str(q).lower())
    for f, op, val in conds:
        if op in ("(.)", "[.]", "contains") and not any(k in f.lower() for k in skip):
            for x in (val if isinstance(val, list) else [val]):
                terms += SEARCH_WORDS.findall(str(x).lower())
    return terms


def _headcount_ok(c, conds):
    rng = ((c.get("basic_info") or {}).get("employee_count_range") or "")
    m = re.match(r"(\d+)\s*[-+]\s*(\d*)", rng)
    if not m:
        return True
    lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
    for f, op, val in conds:
        if "headcount" in f.lower() or "employee" in f.lower():
            try:
                v = float(val[0] if isinstance(val, list) else val)
            except (TypeError, ValueError):
                continue
            if op in ("=>", ">=", ">") and hi < v:
                return False
            if op in ("=<", "<=", "<") and lo > v:
                return False
    return True


def replay(idx, endpoint, body):
    limit = body.get("limit", 25)
    conds = L.leaf_conditions(body.get("filters"))
    if endpoint == "company/search":
        ctry = want_countries(conds)
        terms = _text_terms(body, conds)
        res = []
        for c in idx.companies:
            if ctry and iso((c.get("locations") or {}).get("country") or "") not in ctry:
                continue
            if not _headcount_ok(c, conds):
                continue
            score = sum(1 for t in set(terms) if t in c["_text"])
            if terms and score == 0:
                continue
            res.append((-score, (c.get("basic_info") or {}).get("name") or "", c))
        res.sort(key=lambda x: (x[0], x[1]))
        out = []
        for _, _, c in res[:limit]:
            out.append({k: v for k, v in c.items() if k != "_text"})
        return {"companies": out}
    if endpoint == "person/search":
        ids, titles = set(), []
        for f, op, val in conds:
            fl = f.lower()
            if fl.endswith("crustdata_company_id"):
                for x in (val if isinstance(val, list) else [val]):
                    try:
                        ids.add(int(x))
                    except (TypeError, ValueError):
                        pass
            elif "title" in fl and val is not None:
                titles += [str(x).lower() for x in (val if isinstance(val, list) else [val])]
        ctry = want_countries(conds)
        inds = []
        for f, op, val in conds:
            if "industr" in f.lower() or f.lower() == "keyword":
                inds += [str(x).lower() for x in (val if isinstance(val, list) else [val])]
        has_id_filter = any(f.lower().endswith("crustdata_company_id") for f, _, _ in conds)
        pool = []
        if has_id_filter:
            pass
        if ids:
            for i in ids:
                pool += idx.people_by_co.get(i, [])
        elif not has_id_filter:
            pool = list(idx.people.values())
        out, seen = [], set()
        for p in pool:
            pid = p.get("crustdata_person_id")
            if pid in seen:
                continue
            bp = p.get("basic_profile") or {}
            t = ((bp.get("current_title") or "") + " " + (bp.get("headline") or "")).lower()
            if titles and not any(x in t for x in titles):
                continue
            if ctry and iso((bp.get("location") or {}).get("country") or "") not in ctry:
                continue
            if inds:
                cur = (((p.get("experience") or {}).get("employment_details") or {}).get("current") or [{}])[0]
                ct = " ".join([" ".join(cur.get("company_industries") or []), cur.get("name") or "", bp.get("headline") or ""]).lower()
                if not any(x in ct for x in inds):
                    continue
            seen.add(pid)
            out.append(p)
            if len(out) >= limit:
                break
        return {"profiles": out}
    if endpoint == "person/contact/enrich":
        urls = body.get("professional_network_profile_urls") or []
        out = []
        for u in urls[:25]:
            ct = idx.contacts.get(str(u).lower())
            out.append(ct or {"matched_on": u, "match_type": "professional_network_profile_url",
                              "match_status": "no_match", "matches": []})
        return out
    if endpoint == "job/search":
        titles = []
        for f, op, val in conds:
            if "title" in f.lower() and val is not None:
                titles += [str(x).lower() for x in (val if isinstance(val, list) else [val])]
        ctry = want_countries(conds)
        out = []
        for j in idx.jobs:
            t = ((j.get("job_details") or {}).get("title") or "").lower()
            if titles and not any(x in t for x in titles):
                continue
            if ctry and iso((j.get("location") or {}).get("country") or "") not in ctry:
                continue
            out.append(j)
            if len(out) >= limit:
                break
        return {"job_listings": out}
    return {}


def estimate(endpoint, body, resp):
    if endpoint == "person/contact/enrich":
        return float(len(body.get("professional_network_profile_urls") or []))
    n = len(resp.get("companies") or resp.get("profiles") or resp.get("job_listings") or []) if isinstance(resp, dict) else 0
    return round(n * (0.25 if endpoint == "person/search" else 0.03), 4)


def upfront(endpoint, body):
    if endpoint == "person/contact/enrich":
        return float(len(body.get("professional_network_profile_urls") or []))
    return round(body.get("limit", 25) * (0.25 if endpoint == "person/search" else 0.03), 4)


def result_count(endpoint, resp):
    if isinstance(resp, list):
        return sum(1 for x in resp if x.get("match_status") == "matched")
    if isinstance(resp, dict):
        return len(resp.get("companies") or resp.get("profiles") or resp.get("job_listings") or [])
    return 0


# ================================================================= live (only if key file exists; never used while off)
_live_lock = threading.Lock()
_live_last = {"search": 0.0, "enrich": 0.0}
_bal = {"t": 0, "v": None}


def live_call(endpoint, body):
    with open(LIVE_KEY_FILE) as f:
        key = f.readline().strip()
    hdr = {"authorization": "Bearer " + key, "x-api-version": "2025-11-01", "content-type": "application/json"}
    kind, gap = ("enrich", 4.0) if "enrich" in endpoint else ("search", 12.0)
    with _live_lock:
        if time.time() - _bal["t"] > 60:
            try:
                r = urllib.request.urlopen(urllib.request.Request("https://api.crustdata.com/user/credits", headers=hdr), timeout=20)
                j = json.loads(r.read())
                _bal.update(t=time.time(), v=j.get("credits") if isinstance(j, dict) else None)
            except Exception:
                pass
        if isinstance(_bal["v"], (int, float)) and _bal["v"] < 1000:
            return 402, {"error": "global_credit_floor", "detail": "balance below 1000"}
        wait = _live_last[kind] + gap - time.time()
        if wait > 0:
            time.sleep(wait)
        _live_last[kind] = time.time()
    req = urllib.request.Request("https://api.crustdata.com/" + endpoint, data=json.dumps(body).encode(), headers=hdr, method="POST")
    try:
        r = urllib.request.urlopen(req, timeout=60)
        return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except Exception:
            return e.code, {"error": "upstream_error"}
    except Exception:
        return 502, {"error": "upstream_unreachable"}


# ================================================================= auth + state
IDX = Index()
_key_cache = {"mtime": 0, "data": {}}
_sess_lock = threading.Lock()
_fail = []


def agent_keys():
    try:
        m = os.stat(KEYS_FILE).st_mtime
    except OSError:
        return {}
    if m != _key_cache["mtime"]:
        try:
            _key_cache.update(mtime=m, data=json.load(open(KEYS_FILE)))
        except (OSError, ValueError):
            pass
    return _key_cache["data"]


def key_agent(k):
    if not k:
        return None
    for kk, v in agent_keys().items():
        if hmac.compare_digest(kk, k):
            return v
    return None


def load_sessions():
    try:
        return set(json.load(open(SESS_FILE)))
    except (OSError, ValueError):
        return set()


SESSIONS = load_sessions()


def save_json(path, obj):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def access_code():
    if not os.path.exists(CODE_FILE):
        fd = os.open(CODE_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write("".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(8)) + "\n")
    return open(CODE_FILE).read().strip()


# ================================================================= SSE
CLIENTS = set()
CLIENTS_LOCK = threading.Lock()


def publish(obj):
    data = json.dumps(obj, default=str)
    with CLIENTS_LOCK:
        for q in list(CLIENTS):
            try:
                q.put_nowait(data)
            except queue.Full:
                pass


def new_id(prefix, n=10):
    return "%s_%s" % (prefix, secrets.token_hex(n // 2))


# ================================================================= ledger operations
def ensure_run(run_id, agent_id, goal="", goal_id=None):
    if not run_id:
        return
    with L.WLOCK:
        if not L.one("SELECT 1 x FROM runs WHERE run_id=?", (run_id,)):
            L.write("INSERT INTO runs(run_id,agent_id,goal,started_at,ended_at,status,goal_id) VALUES(?,?,?,?,?,?,?)", (run_id, agent_id, goal, time.time(), None, "running", goal_id))
            publish({"kind": "run", "run_id": run_id, "agent_id": agent_id, "goal": goal, "goal_id": goal_id, "status": "running"})
        elif goal_id:
            L.write("UPDATE runs SET goal_id=? WHERE run_id=? AND goal_id IS NULL", (goal_id, run_id))


def valid_goal(gid):
    return gid if gid and L.one("SELECT 1 x FROM goals WHERE goal_id=?", (gid,)) else None


def create_goal(b, owner=""):
    """legacy + v3: create and lock a job. checkpoints (list) optional; else template by keywords."""
    title = str(b.get("title", "")).strip()[:200]
    if not title:
        return None
    try:
        target = max(1, int(b.get("target", 1)))
    except (TypeError, ValueError):
        target = 1
    by = b.get("drafted_by") if b.get("drafted_by") in ("agent", "template", "human-edited") else None
    g = L.create_job(title, str(b.get("task") or "")[:2000], b.get("checkpoints"), b.get("template"), target, owner, drafted_by=by)
    if g:
        publish({"kind": "goal", "goal_id": g["goal_id"], "title": title})
    return g


def root_of(parent, qid):
    if parent:
        r = L.one("SELECT root_query_id FROM queries WHERE query_id=?", (parent,))
        if r:
            return r["root_query_id"] or parent
    return qid


def refs_of(endpoint, resp):
    ids = []
    if isinstance(resp, dict):
        for c in resp.get("companies") or []:
            ids.append(c.get("crustdata_company_id"))
        for p in resp.get("profiles") or []:
            cur = (((p.get("experience") or {}).get("employment_details") or {}).get("current") or [{}])
            ids.append((cur[0] if cur else {}).get("crustdata_company_id"))
    return [str(i) for i in dict.fromkeys(ids) if i is not None]


def record_query(agent_id, run_id, step, parent, endpoint, body, status, count, credits, latency, qid, md, ents,
                 goal_id=None, trace=None, refs=()):
    now = time.time()
    declared = bool(step.strip())
    with L.WLOCK:
        c = L.conn()
        c.execute("INSERT INTO queries(query_id,agent_id,run_id,step,parent_query_id,endpoint,mode,request_json,status_code,"
                  "result_count,credits_est,latency_ms,created_at,goal_id,intent,intent_source,intent_confidence,trace_json,infer_state,root_query_id)"
                  " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (qid, agent_id, run_id, step, parent, endpoint, md, json.dumps(body)[:20000], status, count, credits, latency, now,
                   goal_id, step.strip() if declared else None, "declared" if declared else None, 1.0 if declared else None,
                   json.dumps(trace or {}), None if status < 400 else "skip", root_of(parent, qid)))
        for e in ents:
            c.execute("INSERT OR IGNORE INTO entities VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (e["lead_id"], qid, e["kind"], e["name"], e["company"], e["domain"], e["email"], e["profile_url"],
                       e["title"], e["country"]))
        for x in refs:
            c.execute("INSERT OR IGNORE INTO query_refs VALUES(?,?)", (qid, x))
        c.commit()
        L.bump()
    if goal_id and L.one("SELECT 1 x FROM checkpoints WHERE goal_id=? AND event_type='results_returned'", (goal_id,)):
        L.recompute_hits(query_ids={qid})
    r = L.query_rows("WHERE query_id=?", (qid,), 1)
    if r:
        publish(dict(r[0], kind="query"))
    INFER_WAKE.set()


def add_event(agent_id, run_id, query_id, lead_id, etype, detail, simulated, method="none", event_id=None, trust="self"):
    ev = {"event_id": event_id or new_id("ev", 12), "ts": time.time(), "agent_id": agent_id, "run_id": run_id, "query_id": query_id,
          "lead_id": lead_id, "type": etype, "detail_json": json.dumps(detail or {}), "simulated": 1 if simulated else 0,
          "match_method": method, "trust": trust}
    L.write("INSERT INTO events(event_id,ts,agent_id,run_id,query_id,lead_id,type,detail_json,simulated,match_method,trust) "
            "VALUES(:event_id,:ts,:agent_id,:run_id,:query_id,:lead_id,:type,:detail_json,:simulated,:match_method,:trust)", ev)
    try:
        L.recompute_hits(event_ids=[ev["event_id"]])
    except Exception:
        pass
    publish(dict(ev, kind="event", detail=detail or {}))
    return ev


def resolve_lead(email, domain, agent_id=None):
    """returns (lead_id, query_id, method) from the entities table."""
    cands, method = [], "none"
    if email:
        method = "email"
        cands = L.rows("SELECT e.lead_id, e.query_id, q.agent_id, q.created_at FROM entities e JOIN queries q USING(query_id) "
                       "WHERE e.email=? AND q.simulated=0 ORDER BY q.created_at", (email.lower(),))
        if not cands and "@" in email:
            domain = domain or email.split("@")[-1]
    if not cands and domain:
        method = "domain"
        cands = L.rows("SELECT e.lead_id, e.query_id, q.agent_id, q.created_at FROM entities e JOIN queries q USING(query_id) "
                       "WHERE e.domain=? AND q.simulated=0 ORDER BY q.created_at", (domain.lower(),))
    if not cands:
        return L.fingerprint(email=email, domain=domain), None, "none"
    mine = [c for c in cands if c["agent_id"] == agent_id]
    c = (mine or cands)[0]
    return c["lead_id"], c["query_id"], method


def lead_first_query(lead_id, agent_id):
    r = L.rows("SELECT e.query_id, q.agent_id FROM entities e JOIN queries q USING(query_id) WHERE e.lead_id=? AND q.simulated=0 ORDER BY q.created_at", (lead_id,))
    mine = [x for x in r if x["agent_id"] == agent_id]
    x = (mine or r or [None])[0]
    return x["query_id"] if x else None


# ================================================================= intent inference (async, never blocks gateway)
INFER_WAKE = threading.Event()
_infer_sem = threading.Semaphore(2)
_infer_claim = threading.Lock()


_LB = os.path.expanduser("~/.local/bin/claude")
CLAUDE_BIN = os.environ.get("YIELD_CLAUDE_BIN") or (_LB if os.path.exists(_LB) else "claude")  # the systemd PATH finds an older /usr/bin/claude


def claude_run(prompt, model, timeout=90):
    env = {k: v for k, v in os.environ.items() if k not in ASK_ENV_DROP}
    cwd = os.path.join(VAR, "ask_cwd")
    os.makedirs(cwd, exist_ok=True)
    cmd = [CLAUDE_BIN, "-p", "--model", model, "--tools", "", "--setting-sources", "", "--strict-mcp-config",
           "--disable-slash-commands", "--no-session-persistence"]
    p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, env=env, cwd=cwd)
    return (p.stdout or "").strip()


def heuristic_intent(endpoint, body):
    hs = L.humanize(body)
    return "Run a %s (%s)" % (endpoint.replace("/", " "), "; ".join(hs[:3]) or "no filters")


def infer_batch():
    with _infer_claim:
        batch = L.rows("SELECT query_id, agent_id, run_id, endpoint, request_json, step, goal_id, infer_tries FROM queries "
                       "WHERE infer_state IS NULL AND infer_tries<2 ORDER BY created_at LIMIT 10")
        if not batch:
            return False
        for q in batch:
            L.write("UPDATE queries SET infer_state='running' WHERE query_id=?", (q["query_id"],))
    goals = L.rows("SELECT goal_id, title, success_metric FROM goals WHERE status='open'")
    items = []
    for q in batch:
        try:
            body = json.loads(q["request_json"] or "{}")
        except ValueError:
            body = {}
        prev = [r["step"] for r in L.rows("SELECT step FROM queries WHERE run_id=? AND step!='' AND query_id!=? ORDER BY created_at DESC LIMIT 5",
                                          (q["run_id"], q["query_id"]))] if q["run_id"] else []
        items.append({"query_id": q["query_id"], "endpoint": q["endpoint"], "filters": L.humanize(body),
                      "declared_step": q["step"] or None, "earlier_steps_in_run": prev, "has_goal": bool(q["goal_id"])})
    prompt = ("You label why AI agents made data searches. For each query below write ONE plain-English sentence stating its intent "
              "(what the agent is trying to achieve), and a confidence 0-1. If has_goal is false, also pick the best matching open goal: "
              "set suggested_goal_id to its id, or if none fits set suggested_goal_title to a short new goal title. "
              "Reply with ONLY a JSON array of objects: {\"query_id\",\"intent\",\"confidence\",\"suggested_goal_id\",\"suggested_goal_title\"} "
              "(use null where not applicable).\n\nOPEN GOALS:\n" + json.dumps(goals) + "\n\nQUERIES:\n" + json.dumps(items))
    res = {}
    try:
        out = claude_run(prompt, "haiku")
        m = re.search(r"\[.*\]", out, re.S)
        for r in json.loads(m.group(0)) if m else []:
            res[r.get("query_id")] = r
    except Exception:
        pass
    valid = {g["goal_id"] for g in goals}
    for q in batch:
        r = res.get(q["query_id"])
        if r and str(r.get("intent") or "").strip():
            intent = str(r["intent"]).strip()[:300]
            try:
                conf = max(0.0, min(1.0, float(r.get("confidence"))))
            except (TypeError, ValueError):
                conf = 0.5
            sg = r.get("suggested_goal_id") if r.get("suggested_goal_id") in valid else None
            st = str(r.get("suggested_goal_title") or "").strip()[:200] or None if not sg else None
            L.write("UPDATE queries SET inferred_intent=?, intent=COALESCE(intent,?), "
                    "intent_source=COALESCE(intent_source,'inferred'), intent_confidence=COALESCE(intent_confidence,?), "
                    "suggested_goal_id=?, suggested_goal_title=?, infer_state='done' WHERE query_id=?",
                    (intent, intent, conf, sg, st, q["query_id"]))
        else:
            tries = q["infer_tries"] + 1
            if tries >= 2:
                try:
                    h = heuristic_intent(q["endpoint"], json.loads(q["request_json"] or "{}"))
                except ValueError:
                    h = q["endpoint"]
                L.write("UPDATE queries SET inferred_intent=?, intent=COALESCE(intent,?), intent_source=COALESCE(intent_source,'inferred'),"
                        " intent_confidence=COALESCE(intent_confidence,0.2), infer_state='failed', infer_tries=? WHERE query_id=?",
                        (h, h, tries, q["query_id"]))
            else:
                L.write("UPDATE queries SET infer_state=NULL, infer_tries=? WHERE query_id=?", (tries, q["query_id"]))
        r2 = L.query_rows("WHERE query_id=?", (q["query_id"],), 1)
        if r2:
            publish(dict(r2[0], kind="query"))
    return True


def infer_loop():
    while True:
        INFER_WAKE.wait(5)
        INFER_WAKE.clear()
        try:
            with _infer_sem:
                while infer_batch():
                    pass
        except Exception:
            time.sleep(5)


# ================================================================= job drafting (runtime, by claude -p haiku)
_draft_sem = threading.Semaphore(2)
RECORDED_DRAFTS = os.path.join(HERE, "scripts", "recorded_drafts.json")


def _draft_prompt(task):
    ex = []
    for k in ("outbound-sales", "ai-answer"):
        ex.append({"task": "(example: %s)" % L.TEMPLATES[k]["title"], "title": L.TEMPLATES[k]["title"], "checkpoints": L.template_checkpoints(k)})
    return ("You design CHECKPOINTS for a job an AI agent is doing with paid data searches. A checkpoint is a milestone, observable later, "
            "that shows the searches made progress. Write 3 to 7 checkpoints SPECIFIC to the task below, in order, from first sign of progress to "
            "the final outcome the customer cares about. Do not copy the examples; they only show the format and level of detail.\n"
            "Each checkpoint: name (plain words, <=6 words), event_type (a short snake_case slug naming the event that proves it, e.g. "
            "'pilot_signed', 'dataset_delivered'; you may reuse email_found, exported, email_sent, replied, meeting_booked, deal_won, cited, "
            "answer_accepted, or results_returned when they fit), trust ('verified' = an outside system such as inbox, CRM, calendar or the customer's "
            "app confirms it; 'judged' = Payoff can check it against the recorded search results; 'self' = only the agent says so), "
            "proof (one plain sentence: how the proof arrives, e.g. 'the reply lands in the outreach inbox'), window_days (a number: how many days "
            "after the search to wait before calling it missed; realistic for this kind of work), is_success (true for EXACTLY ONE: the checkpoint that "
            "means the job paid off).\n"
            "Also give a short plain title for the job. Reply with ONLY JSON: {\"title\": str, \"checkpoints\": [..]}.\n\n"
            "EXAMPLES OF FORMAT:\n" + json.dumps(ex) + "\n\nTASK:\n" + task.strip()[:1500])


def draft_job(task, allow_template=True):
    """Ask claude -p (haiku, subscription only) for task-specific checkpoints. Falls back to a keyword-picked template.
    returns {title, task, checkpoints, template, drafted_by, source} or None when claude failed and allow_template is False."""
    task = str(task or "").strip()
    cps, title = None, ""
    if task and _draft_sem.acquire(timeout=30):
        try:
            out = claude_run(_draft_prompt(task), "haiku", 60)
            m = re.search(r"\{.*\}", out, re.S)
            d = json.loads(m.group(0)) if m else {}
            cps = L.normalize_checkpoints(d.get("checkpoints"))
            title = str(d.get("title") or "").strip()[:120]
        except Exception:
            cps = None
        finally:
            _draft_sem.release()
    if cps:
        return {"title": title or task[:80], "task": task, "checkpoints": cps, "template": None, "drafted_by": "agent", "source": "claude"}
    if not allow_template:
        return None
    t = L.pick_template(task)
    return {"title": task[:80] or L.TEMPLATES[t]["title"], "task": task, "checkpoints": L.template_checkpoints(t), "template": t,
            "drafted_by": "template", "source": "template"}


def job_payload(gid):
    g = L.one("SELECT * FROM goals WHERE goal_id=?", (gid,))
    return L.job_view(g) if g else None


# ================================================================= ask
_ask_sem = threading.Semaphore(2)
_ask_cache = {}
ASK_ENV_DROP = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX")


def overview():
    ags = []
    for a in L.rows("SELECT * FROM agents WHERE 1=1" + L.simw() + " ORDER BY created_at"):
        s = L.agent_stats(a["agent_id"])
        ags.append(dict(agent_id=a["agent_id"], display_name=a["display_name"], purpose=a["purpose"], **s))
    t = L.agent_stats()
    day0 = time.time() - (time.time() % 86400)
    today = L.one("SELECT COALESCE(SUM(credits_est),0) c FROM queries WHERE created_at>=?" + L.simw(), (day0,))["c"]
    return {"credits_spent_today": round(today, 2), "agents": ags, "totals": t, "mode": mode()}


def ask(question):
    key = question.strip().lower()
    hit = _ask_cache.get(key)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    qs = L.query_rows("", (), 100)
    digest = {"overview": overview(), "goals": [L.goal_view(g) for g in L.rows("SELECT * FROM goals")],
              "queries": [{k: q[k] for k in ("query_id", "agent_id", "run_id", "step", "endpoint", "result_count", "credits_est",
                                              "leads", "emails", "actions", "outcomes", "verdict", "verdict_reason", "parent_query_id", "goal_id", "intent")}
                          for q in qs]}
    prompt = ("You are Payoff's analyst. Answer ONLY from the JSON ledger digest below, in plain language for a non-technical reader. "
              "Cite the query ids (like q_ab12cd34ef) you rely on. If the digest does not contain the answer, say \"not in the ledger\". "
              "Be brief.\n\nLEDGER DIGEST:\n" + json.dumps(digest, default=str) + "\n\nQUESTION: " + question.strip()[:1000])
    env = {k: v for k, v in os.environ.items() if k not in ASK_ENV_DROP}
    cwd = os.path.join(VAR, "ask_cwd")
    os.makedirs(cwd, exist_ok=True)
    cmd = ["claude", "-p", "--model", "sonnet", "--tools", "", "--setting-sources", "", "--strict-mcp-config",
           "--disable-slash-commands", "--no-session-persistence"]
    if not _ask_sem.acquire(timeout=30):
        return {"answer": "Busy, try again in a moment.", "used": []}
    try:
        p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=90, env=env, cwd=cwd)
        ans = (p.stdout or "").strip() or "No answer (claude exited %s)." % p.returncode
    except subprocess.TimeoutExpired:
        ans = "The analyst took too long. Try a narrower question."
    except FileNotFoundError:
        ans = "claude CLI not found on the server."
    finally:
        _ask_sem.release()
    known = {q["query_id"] for q in qs}
    used = [x for x in dict.fromkeys(re.findall(r"q_[0-9a-f]{10}", ans)) if x in known]
    res = {"answer": ans, "used": used}
    _ask_cache[key] = (time.time(), res)
    return res


# ================================================================= HTTP
LOGIN_HTML = """<!doctype html><meta name=viewport content="width=device-width,initial-scale=1"><title>Payoff login</title><link rel="icon" href="data:image/svg+xml,%%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%%3E%%3Crect width='32' height='32' rx='8' fill='%%23f26522'/%%3E%%3C/svg%%3E">
<style>body{font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;background:#fff;color:#101418;display:grid;place-items:center;height:100vh;margin:0}
form{width:min(320px,86vw)}h1{font-size:28px;margin:0 0 6px}p{color:#475569;margin:0 0 18px}input{width:100%%;box-sizing:border-box;padding:12px;font-size:16px;border:1px solid #cbd5e1;border-radius:8px}
button{margin-top:12px;width:100%%;padding:12px;font-size:16px;border:0;border-radius:8px;background:#101418;color:#fff;cursor:pointer}.e{color:#b00020;margin-top:10px}
@media(prefers-color-scheme:dark){body{background:#101418;color:#f3f4f6}input{background:#1b2127;color:#fff;border-color:#334155}button{background:#ffd84a;color:#101418}}</style>
<form method=post action=/login><h1>Payoff</h1><p>Enter the access code.</p><input name=code autofocus autocomplete=off placeholder="access code">%s<button>Open</button></form>"""
PLACEHOLDER = b"<!doctype html><meta charset=utf-8><title>Payoff</title><body style='font-family:system-ui;padding:40px'><h1>Payoff</h1><p>UI is not deployed yet. The API is live at /api/overview.</p>"
CTYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
          ".svg": "image/svg+xml", ".png": "image/png", ".json": "application/json", ".ico": "image/x-icon", ".woff2": "font/woff2"}


import uuid
from live_performance import my_performance
LIVE_DIR = os.path.join(VAR, "live")
LIVE_RUN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agents", "live", "run_live.py")
_live_lock = threading.Lock()
_live_procs = {}                                         # run_id -> Popen
LIVE_MAX_CONCURRENT, LIVE_MAX_PER_DAY = 2, 20

def live_start(task):
    task = (task or "").strip()[:500]
    if len(task) < 8:
        return 400, {"error": "task_too_short"}
    os.makedirs(LIVE_DIR, mode=0o700, exist_ok=True)
    with _live_lock:
        for r, p in list(_live_procs.items()):
            if p.poll() is not None:
                _live_procs.pop(r)
        if len(_live_procs) >= LIVE_MAX_CONCURRENT:
            return 429, {"error": "too_many_live_runs"}
        day0 = time.time() - (time.time() % 86400)
        if sum(1 for f in glob.glob(os.path.join(LIVE_DIR, "live_*.jsonl")) if os.path.getmtime(f) >= day0) >= LIVE_MAX_PER_DAY:
            return 429, {"error": "daily_live_limit"}
        run_id = "live_" + time.strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex[:4]
        out = os.path.join(LIVE_DIR, run_id + ".jsonl")
        open(out, "a").close()
        # run_live.py generates its own run_id for the first event; the file name (run_id here) is what the UI uses
        _live_procs[run_id] = subprocess.Popen([sys.executable, LIVE_RUN, "--task", task, "--out", out],
                                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                                               env=dict(os.environ, PATH=os.path.dirname(CLAUDE_BIN) + os.pathsep + os.environ.get("PATH", "") if os.path.isabs(CLAUDE_BIN) else os.environ.get("PATH", "")))
    return 200, {"run_id": run_id}

def live_events(run_id, offset):
    if not re.fullmatch(r"live_[0-9T]+_[0-9a-f]{4}", run_id or ""):
        return 404, {"error": "unknown_run"}
    f = os.path.join(LIVE_DIR, run_id + ".jsonl")
    if not os.path.exists(f):
        return 404, {"error": "unknown_run"}
    lines = open(f).read().splitlines()
    ev = [json.loads(x) for x in lines[offset:] if x.strip()]
    p = _live_procs.get(run_id)
    finished = any(e["kind"] in ("done", "error") for e in ev) or (p is not None and p.poll() is not None)
    return 200, {"events": ev, "next_offset": len(lines), "finished": finished}



class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Payoff"

    def log_message(self, *a):
        pass

    # ---- helpers
    def send(self, code, body=b"", ctype="application/json", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, default=str).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            self.send(413, {"error": "body_too_large"}, headers={"Connection": "close"})
            self.close_connection = True
            return None
        raw = self.rfile.read(n) if n else b""
        return raw

    def json_body(self):
        raw = self.body()
        if raw is None:
            return None
        if not raw:
            return {}
        try:
            d = json.loads(raw)
        except ValueError:
            self.send(400, {"error": "invalid_json"})
            return None
        if not isinstance(d, dict):
            self.send(400, {"error": "json_object_expected"})
            return None
        return d

    def cookie_ok(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "yield_session" and v in SESSIONS:
                return True
        return False

    def agent(self):
        return key_agent((self.headers.get("x-payoff-key") or self.headers.get("x-yield-key")))

    # ---- routing
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        u = urlparse(self.path)
        p, qs = u.path, parse_qs(u.query)
        L.set_hist((qs.get("history") or ["1"])[0] != "0")
        if p == "/healthz":
            return self.send(200, "ok", "text/plain")
        if p == "/login":
            return self.send(200, LOGIN_HTML % "", "text/html; charset=utf-8")
        if p == "/logout":
            return self.send(302, b"", headers={"Location": "/login", "Set-Cookie": "yield_session=; Max-Age=0; Path=/; HttpOnly; SameSite=Lax"})
        if not self.cookie_ok() and not (p in ("/api/goals", "/api/jobs", "/api/learned", "/v1/my/performance") and self.agent()):
            if p.startswith("/api/"):
                return self.send(401, {"error": "login_required"})
            return self.send(302, b"", headers={"Location": "/login"})
        if p.startswith("/api/") or p == "/v1/my/performance":
            return self.api_get(p, qs)
        return self.static(p)

    def static(self, p):
        if p in ("/", ""):
            p = "/index.html"
        fp = os.path.realpath(os.path.join(STATIC, p.lstrip("/")))
        if not fp.startswith(os.path.realpath(STATIC) + os.sep) or not os.path.isfile(fp):
            if p == "/index.html":
                return self.send(200, PLACEHOLDER, "text/html; charset=utf-8")
            return self.send(404, {"error": "not_found"})
        with open(fp, "rb") as f:
            data = f.read()
        self.send(200, data, CTYPES.get(os.path.splitext(fp)[1], "application/octet-stream"))

    def api_get(self, p, qs):
        q1 = lambda k, d="": (qs.get(k) or [d])[0]
        try:
            lim = max(1, min(int(q1("limit", "200")), 500))
        except ValueError:
            lim = 200
        if p == "/api/mode":
            banner = ("Replay mode: recorded Crustdata data, no live calls are being made." if mode() == "replay"
                      else "Live mode: searches go to Crustdata and use real credits.")
            return self.send(200, dict(mode=mode(), banner=banner, **IDX.counts(), index_ready=IDX.ready))
        if p == "/api/overview":
            return self.send(200, overview())
        if p == "/api/queries":
            w, a = [], []
            if q1("agent"):
                w.append("agent_id=?"); a.append(q1("agent"))
            if q1("run"):
                w.append("run_id=?"); a.append(q1("run"))
            return self.send(200, L.query_rows("WHERE " + " AND ".join(w) if w else "", a, lim))
        m = re.fullmatch(r"/api/query/(q_[0-9a-f]+)", p)
        if m:
            return self.send(200, self.query_detail(m.group(1)))
        if p == "/api/runs":
            sql, a = "SELECT * FROM runs", ()
            if q1("agent"):
                sql += " WHERE agent_id=?"; a = (q1("agent"),)
            rs = L.rows(sql + " ORDER BY started_at DESC LIMIT ?", a + (lim,))
            for r in rs:
                s = L.one("SELECT COUNT(*) queries, COALESCE(SUM(credits_est),0) credits FROM queries WHERE run_id=?", (r["run_id"],))
                r.update(queries=s["queries"], credits=round(s["credits"], 2),
                         events=L.one("SELECT COUNT(*) n FROM events WHERE run_id=?", (r["run_id"],))["n"])
            return self.send(200, rs)
        m = re.fullmatch(r"/api/run/([\w.\-]+)", p)
        if m:
            r = L.one("SELECT * FROM runs WHERE run_id=?", (m.group(1),))
            if not r:
                return self.send(404, {"error": "no_such_run"})
            qs_ = L.query_rows("WHERE run_id=?", (r["run_id"],), 500)
            qs_.sort(key=lambda x: x["created_at"])
            ev = L.rows("SELECT * FROM events WHERE run_id=? ORDER BY ts", (r["run_id"],))
            for e in ev:
                e["detail"] = json.loads(e.pop("detail_json") or "{}")
            return self.send(200, dict(r, queries=qs_, events=ev))
        if p == "/api/summary":
            return self.send(200, L.summary())
        if p == "/api/templates":
            return self.send(200, [{"template": k, "title": t["title"], "checkpoints": L.template_checkpoints(k)} for k, t in L.TEMPLATES.items()])
        if p == "/api/jobs":
            js = L.jobs_list()
            return self.send(200, js, headers={"x-yield-simulated-share": str(L.sim_share(L.model()["chains"]))})
        m = re.fullmatch(r"/api/job/(g_[0-9a-f]+)", p)
        if m:
            g = L.one("SELECT * FROM goals WHERE goal_id=?", (m.group(1),))
            if not g:
                return self.send(404, {"error": "no_such_job"})
            jv = L.job_view(g)
            cs = L.build_chains(g["goal_id"])
            return self.send(200, dict(jv, job=jv, cohorts=L.cohorts(g["goal_id"]), chains=cs[:300], chains_total=len(cs), simulated_share=L.sim_share(cs)))
        if p == "/api/trend":
            return self.send(200, L.trend())
        if p == "/v1/my/performance":
            ag = self.agent()
            if not ag:
                return self.send(401, {"error": "invalid_key"})
            pd = q1("period_days")
            return self.send(200, my_performance(ag["agent_id"], int(pd) if pd and pd.isdigit() else None, q1("job") or q1("job_id") or None))
        m = re.fullmatch(r"/api/live/(live_[0-9T]+_[0-9a-f]{4})", p)      # UI session only
        if m:
            off = q1("offset")
            st, body = live_events(m.group(1), int(off) if off and off.isdigit() else 0)
            return self.send(st, body)
        if p == "/api/learned":
            return self.send(200, L.learned(q1("job") or None))
        if p == "/api/chains":
            cs = L.build_chains(q1("goal") or q1("job") or None)
            try:
                cl = max(1, min(int(q1("limit", "300")), 2000))
            except ValueError:
                cl = 300
            hdr = {"x-yield-simulated-share": str(L.sim_share(cs)), "x-yield-total": str(len(cs))}
            return self.send(200, cs[:cl], headers=hdr)
        m = re.fullmatch(r"/api/chain/(q_[0-9a-f]+)", p)
        if m:
            c = L.build_chains(root=m.group(1), detail=True)
            return self.send(200, c[0]) if c else self.send(404, {"error": "no_such_chain"})
        if p == "/api/goals":
            return self.send(200, [L.goal_view(g) for g in L.rows("SELECT * FROM goals WHERE 1=1" + L.simw() + " ORDER BY created_at DESC")])
        m = re.fullmatch(r"/api/goal/(g_[0-9a-f]+)", p)
        if m:
            g = L.one("SELECT * FROM goals WHERE goal_id=?", (m.group(1),))
            if not g:
                return self.send(404, {"error": "no_such_goal"})
            gv = L.goal_view(g, True)
            v = dict(gv, goal=gv)
            v["queries"] = L.query_rows("WHERE goal_id=?", (g["goal_id"],), lim)
            v["runs"] = L.rows("SELECT * FROM runs WHERE goal_id=? OR run_id IN (SELECT run_id FROM queries WHERE goal_id=?) "
                               "ORDER BY started_at DESC", (g["goal_id"], g["goal_id"]))
            return self.send(200, v)
        if p == "/api/unassigned":
            return self.send(200, {"queries": [self.with_suggestion(q) for q in L.query_rows("WHERE goal_id IS NULL AND status_code<400", (), lim)]})
        if p == "/api/events/stream":
            return self.sse()
        return self.send(404, {"error": "not_found"})

    def with_suggestion(self, q):
        sg = q.get("suggested_goal_id")
        g = L.one("SELECT title FROM goals WHERE goal_id=?", (sg,)) if sg else None
        if sg and not g:
            q["suggested_goal_id"] = None
        elif g:
            q["suggested_goal_title"] = g["title"]
        return q

    def query_detail(self, qid):
        raw = L.one("SELECT * FROM queries WHERE query_id=?", (qid,))
        if not raw:
            return {"error": "no_such_query"}
        row = self.with_suggestion(L.query_rows("WHERE query_id=?", (qid,), 1)[0])
        try:
            row["trace"] = json.loads(raw["trace_json"] or "{}")
        except ValueError:
            row["trace"] = {}
        g = L.one("SELECT title FROM goals WHERE goal_id=?", (raw["goal_id"],)) if raw["goal_id"] else None
        row["goal_title"] = g["title"] if g else None
        try:
            body = json.loads(raw["request_json"] or "{}")
        except ValueError:
            body = {}
        row["request"] = body
        row["filters_human"] = L.humanize(body)
        row["entities"] = L.rows("SELECT * FROM entities WHERE query_id=? LIMIT 200", (qid,))
        ev = L.rows("SELECT * FROM events WHERE query_id=? ORDER BY ts", (qid,))
        for e in ev:
            e["detail"] = json.loads(e.pop("detail_json") or "{}")
        row["events"] = ev
        row["parent"] = (L.query_rows("WHERE query_id=?", (raw["parent_query_id"],), 1) or [None])[0] if raw["parent_query_id"] else None
        row["children"] = L.query_rows("WHERE parent_query_id=?", (qid,), 50)
        return row

    def sse(self):
        q = queue.Queue(maxsize=500)
        with CLIENTS_LOCK:
            CLIENTS.add(q)
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
            while True:
                try:
                    data = q.get(timeout=15)
                    self.wfile.write(("data: %s\n\n" % data).encode())
                except queue.Empty:
                    self.wfile.write(b": keep-alive\n\n")
                self.wfile.flush()
        except (OSError, ValueError):
            pass
        finally:
            with CLIENTS_LOCK:
                CLIENTS.discard(q)
            self.close_connection = True

    def do_POST(self):
        try:
            return self._do_POST()
        except (BrokenPipeError, ConnectionResetError):
            raise
        except Exception as e:  # never drop the connection without an answer
            try:
                self.send(500, {"error": "server_error", "detail": type(e).__name__})
            except Exception:
                pass

    def _do_POST(self):
        p = urlparse(self.path).path
        L.set_hist(True)
        if p == "/api/live":
            if not self.cookie_ok():
                return self.send(401, {"error": "login_required"})
            b = self.json_body()
            if b is None:
                return
            st, body = live_start(b.get("task"))
            return self.send(st, body)
        if p == "/login":
            raw = self.body()
            if raw is None:
                return
            now = time.time()
            _fail[:] = [t for t in _fail if now - t < 60]
            if len(_fail) >= 10:
                return self.send(429, LOGIN_HTML % "<p class=e>Too many tries, wait a minute.</p>", "text/html; charset=utf-8")
            code = (parse_qs(raw.decode("utf-8", "ignore")).get("code") or [""])[0].strip().lower()
            if hmac.compare_digest(code.encode(), access_code().lower().encode()):
                tok = secrets.token_urlsafe(32)
                with _sess_lock:
                    SESSIONS.add(tok)
                    save_json(SESS_FILE, sorted(SESSIONS))
                return self.send(302, b"", headers={"Location": "/", "Set-Cookie":
                                 "yield_session=%s; Max-Age=2592000; Path=/; HttpOnly; SameSite=Lax" % tok})
            _fail.append(now)
            return self.send(401, LOGIN_HTML % "<p class=e>Wrong code.</p>", "text/html; charset=utf-8")
        if p.startswith("/gw/crustdata/"):
            return self.gateway(p[len("/gw/crustdata/"):])
        if p == "/v1/events":
            return self.v1_events()
        if p == "/v1/runs":
            ag = self.agent()
            if not ag:
                return self.send(401, {"error": "invalid_key"})
            b = self.json_body()
            if b is None:
                return
            rid = "run_%s_%d" % (re.sub(r"\W", "", ag["agent_id"]), int(time.time()))
            if L.one("SELECT 1 x FROM runs WHERE run_id=?", (rid,)):
                rid += "_" + secrets.token_hex(2)
            gid = valid_goal(b.get("job_id") or b.get("goal_id"))
            if (b.get("job_id") or b.get("goal_id")) and not gid:
                return self.send(400, {"error": "unknown_goal_id"})
            ensure_run(rid, ag["agent_id"], str(b.get("goal", ""))[:500], gid)
            return self.send(200, {"run_id": rid, "goal_id": gid})
        m = re.fullmatch(r"/v1/runs/([\w.\-]+)/end", p)
        if m:
            ag = self.agent()
            if not ag:
                return self.send(401, {"error": "invalid_key"})
            b = self.json_body()
            if b is None:
                return
            st = b.get("status") if b.get("status") in ("done", "failed") else "done"
            r = L.one("SELECT agent_id FROM runs WHERE run_id=?", (m.group(1),))
            if not r or r["agent_id"] != ag["agent_id"]:
                return self.send(404, {"error": "no_such_run"})
            L.write("UPDATE runs SET status=?, ended_at=? WHERE run_id=?", (st, time.time(), m.group(1)))
            publish({"kind": "run", "run_id": m.group(1), "agent_id": ag["agent_id"], "status": st})
            return self.send(200, {"ok": True})
        if p in ("/api/jobs/draft", "/api/jobs", "/v1/jobs"):
            return self.jobs_post(p)
        if p == "/v1/checkpoint" or p == "/api/checkpoint":
            return self.v1_checkpoint()
        if re.fullmatch(r"/api/job/g_[0-9a-f]+/checkpoints", p):
            if not self.cookie_ok() and not self.agent():
                return self.send(401, {"error": "login_required"})
            self.body()
            return self.send(409, {"error": "job_locked", "message": "Checkpoints are locked when a job is created; create a new job instead."})
        if p == "/api/goals":
            ag = self.agent()
            if not ag and not self.cookie_ok():
                return self.send(401, {"error": "login_required"})
            b = self.json_body()
            if b is None:
                return
            g = create_goal(b, ag["agent_id"] if ag else "ui")
            if not g:
                return self.send(400, {"error": "title_required"})
            return self.send(200, L.goal_view(g))
        m = re.fullmatch(r"/api/query/(q_[0-9a-f]+)/assign", p)
        if m:
            if not self.cookie_ok():
                return self.send(401, {"error": "login_required"})
            b = self.json_body()
            if b is None:
                return
            if not L.one("SELECT 1 x FROM queries WHERE query_id=?", (m.group(1),)):
                return self.send(404, {"error": "no_such_query"})
            if b.get("exploration"):
                gid = "exploration"
            elif isinstance(b.get("new_goal"), dict):
                g = create_goal(b["new_goal"], "ui")
                if not g:
                    return self.send(400, {"error": "title_required"})
                gid = g["goal_id"]
            else:
                gid = valid_goal(b.get("goal_id"))
                if not gid:
                    return self.send(400, {"error": "unknown_goal_id"})
            L.write("UPDATE queries SET goal_id=?, intent_source='human', intent=COALESCE(intent, inferred_intent) WHERE query_id=?",
                    (gid, m.group(1)))
            if gid != "exploration":
                L.recompute_hits(goal_id=gid)
            r = L.query_rows("WHERE query_id=?", (m.group(1),), 1)[0]
            publish(dict(r, kind="query"))
            return self.send(200, r)
        if p == "/api/ask":
            if not self.cookie_ok():
                return self.send(401, {"error": "login_required"})
            b = self.json_body()
            if b is None:
                return
            if not str(b.get("question", "")).strip():
                return self.send(400, {"error": "question_required"})
            return self.send(200, ask(str(b["question"])))
        self.send(404, {"error": "not_found"})

    def jobs_post(self, p):
        ag = self.agent()
        if not ag and not self.cookie_ok():
            return self.send(401, {"error": "login_required"})
        b = self.json_body()
        if b is None:
            return
        if p == "/api/jobs/draft":
            task = str(b.get("task", "")).strip()
            if not task:
                return self.send(400, {"error": "task_required"})
            return self.send(200, draft_job(task))
        owner = ag["agent_id"] if ag else "ui"
        if p == "/v1/jobs" or not b.get("checkpoints"):
            # agent path: describe the task, Payoff drafts and locks the checkpoints
            task = str(b.get("task", "") or b.get("title", "")).strip()
            if not task:
                return self.send(400, {"error": "task_required"})
            d = draft_job(task)
            b = dict(b, title=b.get("title") or d["title"], task=task, checkpoints=d["checkpoints"], drafted_by=d["drafted_by"],
                     template=d["template"])
        g = create_goal(b, owner)
        if not g:
            return self.send(400, {"error": "bad_job", "message": "need a title and 2-7 valid checkpoints"})
        return self.send(200, job_payload(g["goal_id"]))

    def v1_checkpoint(self):
        ag = self.agent()
        ck = self.cookie_ok()
        if not ag and not ck:
            return self.send(401, {"error": "invalid_key"})
        b = self.json_body()
        if b is None:
            return
        gid = valid_goal(str(b.get("job_id") or b.get("goal_id") or ""))
        if not gid:
            return self.send(404, {"error": "unknown_job"})
        cps = L.job_checkpoints(gid)
        ref = b.get("checkpoint")
        cp = None
        for c in cps:
            if str(ref).strip().lower() in (c["checkpoint_id"].lower(), c["name"].lower(), c["event_type"]):
                cp = c
        if cp is None and isinstance(ref, int) and 1 <= ref <= len(cps):
            cp = cps[ref - 1]
        if cp is None:
            return self.send(400, {"error": "unknown_checkpoint", "checkpoints": [{"checkpoint_id": c["checkpoint_id"], "name": c["name"]} for c in cps]})
        agent_id = ag["agent_id"] if ag else None
        lead, qid = b.get("lead_id"), b.get("query_id")
        if qid and not L.one("SELECT 1 x FROM queries WHERE query_id=?", (qid,)):
            return self.send(400, {"error": "unknown_query_id"})
        if not lead and (b.get("email") or b.get("domain")):
            lead, rq, _ = resolve_lead(b.get("email"), b.get("domain"), agent_id)
            qid = qid or rq
        if not lead and not qid:
            return self.send(400, {"error": "need_email_lead_or_query"})
        evidence = str(b.get("evidence") or "").strip()[:500]
        trust = "self"
        if evidence and len(evidence) >= 3:
            if lead:
                txt = L.rows("SELECT name,company,domain,email,profile_url,title FROM entities WHERE lead_id=?", (lead,))
            else:
                txt = L.rows("SELECT name,company,domain,email,profile_url,title FROM entities WHERE query_id=?", (qid,))
            blob = " ".join(" ".join(str(x or "") for x in r.values()) for r in txt).lower()
            if evidence.lower() in blob:
                trust = "judged"
        if ck or (ag and ag.get("verifier")):
            trust = "verified"
        agent_id = agent_id or "ui"
        ev = add_event(agent_id, b.get("run_id"), qid, lead, cp["event_type"], {"checkpoint_id": cp["checkpoint_id"], "checkpoint": cp["name"],
                       "evidence": evidence}, bool(b.get("simulated")), "checkpoint", None, trust)
        hs = L.rows("SELECT root_query_id, share, counted, trust FROM checkpoint_hits WHERE event_id=?", (ev["event_id"],))
        return self.send(200, {"event_id": ev["event_id"], "checkpoint_id": cp["checkpoint_id"], "checkpoint": cp["name"], "trust": trust,
                               "counted": any(h["counted"] for h in hs), "credited": hs, "job": job_payload(gid)})

    def v1_events(self):
        ag = self.agent()
        if not ag and not self.cookie_ok():
            return self.send(401, {"error": "invalid_key"})
        b = self.json_body()
        if b is None:
            return
        etype = b.get("type")
        if etype not in L.EVENT_TYPES and not (isinstance(etype, str) and L.SLUG.fullmatch(etype) and etype != "results_returned"):
            return self.send(400, {"error": "bad_type", "allowed": list(L.EVENT_TYPES), "note": "or any snake_case slug for a custom checkpoint"})
        agent_id = ag["agent_id"] if ag else None
        cid = b.get("event_id")
        if cid is not None:
            cid = str(cid)[:100]
            if not re.fullmatch(r"[\w.:\-]+", cid):
                return self.send(400, {"error": "bad_event_id"})
            ex = L.one("SELECT * FROM events WHERE event_id=?", (cid,))
            if ex:
                if agent_id and ex["agent_id"] != agent_id:
                    return self.send(409, {"error": "event_id_in_use"})
                return self.send(200, {"event_id": cid, "lead_id": ex["lead_id"], "query_id": ex["query_id"], "run_id": ex["run_id"],
                                       "match_method": ex["match_method"], "duplicate": True})
        qid = b.get("query_id")
        qrow = L.one("SELECT * FROM queries WHERE query_id=?", (qid,)) if qid else None
        if qid and not qrow:
            return self.send(400, {"error": "unknown_query_id"})
        if qrow:
            agent_id = agent_id or qrow["agent_id"]
        lead = b.get("lead_id")
        method = "query_id" if qid else "none"
        if not lead:
            lead, rq, m2 = resolve_lead(b.get("email"), b.get("domain"), agent_id)
            if not qid and rq:
                qid, method = rq, m2
            if qid and not method:
                method = m2
        elif not qid:
            qid = lead_first_query(lead, agent_id)
            method = "lead_id" if qid else "none"
        if qid and not qrow:
            qrow = L.one("SELECT * FROM queries WHERE query_id=?", (qid,))
        agent_id = agent_id or (qrow["agent_id"] if qrow else "unknown")
        run_id = b.get("run_id") or (qrow["run_id"] if qrow else None)
        if run_id:
            ensure_run(run_id, agent_id)
        trust = "verified" if (not ag or ag.get("verifier")) else "self"
        if b.get("trust") in L.TRUSTS and L.RANK[b["trust"]] < L.RANK[trust]:
            trust = b["trust"]
        ev = add_event(agent_id, run_id, qid, lead, etype, b.get("detail"), b.get("simulated"), method, cid, trust)
        return self.send(200, {"event_id": ev["event_id"], "lead_id": lead, "query_id": qid, "run_id": run_id, "match_method": method})

    # ---- gateway
    def gateway(self, endpoint):
        ag = self.agent()
        if not ag:
            self.body()
            return self.send(401, {"error": "invalid_key"})
        b = self.json_body()
        if b is None:
            return
        if endpoint not in ENDPOINTS:
            return self.send(404, {"error": "unknown_endpoint", "allowed": list(ENDPOINTS)})
        aid = ag["agent_id"]
        fq = b.pop("payoff_from_query_id", None)
        fq = b.pop("yield_from_query_id", None) or fq
        if fq:
            fq = str(fq)
            if endpoint == "person/search":
                ids = [int(r["ext_id"]) for r in L.rows("SELECT ext_id FROM query_refs WHERE query_id=?", (fq,)) if r["ext_id"].lstrip("-").isdigit()] or [-1]
                cond = {"field": "experience.employment_details.current.crustdata_company_id", "type": "in", "value": ids}
                old = b.get("filters")
                b["filters"] = {"op": "and", "conditions": [cond] + ([old] if old else [])}
            elif endpoint == "person/contact/enrich":
                urls = [r["profile_url"] for r in L.rows("SELECT profile_url FROM entities WHERE query_id=? AND kind IN ('person','contact') "
                                                         "AND profile_url!='' GROUP BY profile_url LIMIT 10", (fq,))]
                b["professional_network_profile_urls"] = urls
        try:
            lim = int(b.get("limit", 25))
        except (TypeError, ValueError):
            lim = 25
        b["limit"] = max(1, min(lim, 25))
        if endpoint == "person/contact/enrich":
            urls = b.get("professional_network_profile_urls")
            b["professional_network_profile_urls"] = [str(x) for x in urls][:25] if isinstance(urls, list) else []
        run = ((self.headers.get("x-payoff-run") or self.headers.get("x-yield-run")) or "")[:80] or None
        step = ((self.headers.get("x-payoff-step") or self.headers.get("x-yield-step")) or "")[:300]
        parent = ((self.headers.get("x-payoff-parent-query") or self.headers.get("x-yield-parent-query")) or "").strip() or None
        parent = parent or fq
        if parent and not L.one("SELECT 1 x FROM queries WHERE query_id=?", (parent,)):
            parent = None
        if run and not re.fullmatch(r"[\w.\-]+", run):
            run = None
        hd = self.headers
        trace = {"traceparent": hd.get("traceparent"), "baggage": hd.get("baggage"),
                 "gen_ai.agent.id": hd.get("gen_ai.agent.id") or hd.get("x-gen-ai-agent-id"),
                 "gen_ai.conversation.id": hd.get("gen_ai.conversation.id") or hd.get("x-gen-ai-conversation-id")}
        for part in (trace["baggage"] or "").split(","):
            k, _, v = part.strip().partition("=")
            if k in ("gen_ai.agent.id", "gen_ai.conversation.id") and not trace.get(k):
                trace[k] = v.split(";")[0]
        trace = {k: str(v)[:200] for k, v in trace.items() if v}
        if not run and trace.get("gen_ai.conversation.id"):
            c = re.sub(r"[^\w.\-]", "", trace["gen_ai.conversation.id"])[:60]
            run = "conv_" + c if c else None
        gid = valid_goal((hd.get("x-payoff-job") or hd.get("x-yield-job") or hd.get("x-yield-goal") or "").strip())
        if not gid and run:
            r0 = L.one("SELECT goal_id FROM runs WHERE run_id=?", (run,))
            gid = valid_goal(r0["goal_id"]) if r0 else None
        ensure_run(run, aid, step, gid)
        qid = new_id("q", 10)
        md = mode()
        spent = L.one("SELECT COALESCE(SUM(credits_est),0) c FROM queries WHERE agent_id=?", (aid,))["c"]
        cap = ag.get("credit_cap")
        t0 = time.time()
        if cap is not None and spent + upfront(endpoint, b) > cap:
            err = {"error": "credit_cap_exceeded", "credit_cap": cap, "spent_est": round(spent, 2), "query_id": qid}
            record_query(aid, run, step, parent, endpoint, b, 402, 0, 0, 0, qid, md, [], gid, trace)
            return self.send(402, err, headers={"x-yield-query-id": qid})
        if md == "replay":
            if not IDX.ready:
                return self.send(503, {"error": "index_loading"}, headers={"Retry-After": "5"})
            time.sleep(random.uniform(0.3, 0.9))
            status, resp = 200, replay(IDX, endpoint, b)
        else:
            status, resp = live_call(endpoint, b)
        latency = int((time.time() - t0) * 1000)
        n = result_count(endpoint, resp) if status < 400 else 0
        credits = estimate(endpoint, b, resp) if status < 400 else 0
        ents = L.extract_entities(endpoint, resp, IDX.person_info) if status < 400 else []
        record_query(aid, run, step, parent, endpoint, b, status, n, credits, latency, qid, md, ents, gid, trace, refs_of(endpoint, resp) if status < 400 else ())
        self.send(status, resp, headers={"x-yield-query-id": qid, "x-yield-credits-est": str(credits), "x-yield-mode": md})


class Srv(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64


def issue_key(argv):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--issue-key", required=True)
    ap.add_argument("--cap", type=float, default=100)
    ap.add_argument("--name", default=None)
    ap.add_argument("--verifier", action="store_true", help="events from this key count as verified (an outside system: inbox, CRM, app)")
    ap.add_argument("--purpose", default="")
    a = ap.parse_args(argv)
    L.init()
    os.makedirs(VAR, exist_ok=True)
    keys = {}
    if os.path.exists(KEYS_FILE):
        keys = json.load(open(KEYS_FILE))
    k = "yk_" + secrets.token_hex(16)
    keys[k] = {"agent_id": a.issue_key, "credit_cap": a.cap}
    if a.verifier:
        keys[k]["verifier"] = True
    save_json(KEYS_FILE, keys)
    with L.WLOCK:
        if L.one("SELECT 1 x FROM agents WHERE agent_id=?", (a.issue_key,)):
            L.write("UPDATE agents SET display_name=COALESCE(?,display_name), purpose=CASE WHEN ?!='' THEN ? ELSE purpose END WHERE agent_id=?",
                    (a.name, a.purpose, a.purpose, a.issue_key))
        else:
            L.write("INSERT INTO agents(agent_id,display_name,owner,purpose,created_at) VALUES(?,?,?,?,?)", (a.issue_key, a.name or a.issue_key, "", a.purpose, time.time()))
    print(k)


def main():
    if "--issue-key" in sys.argv:
        return issue_key(sys.argv[1:])
    L.init()
    access_code()
    threading.Thread(target=IDX.load, daemon=True).start()
    for _ in range(2):
        threading.Thread(target=infer_loop, daemon=True).start()
    srv = Srv(("127.0.0.1", PORT), H)
    print("yield listening on 127.0.0.1:%d mode=%s" % (PORT, mode()), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
