import json, os, subprocess, sys, tempfile, time, unittest, urllib.request, urllib.error, urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UNIT_VAR = tempfile.mkdtemp()          # isolated ledger for the in-process unit tests (the HTTP tests get their own)
os.environ["YIELD_VAR"] = UNIT_VAR
sys.path.insert(0, ROOT)
STUB = """#!/usr/bin/env python3
import sys, json
p = sys.stdin.read()
if "CHECKPOINTS" in p:
    print(json.dumps({"title": "Sign pilots with CNC shops", "checkpoints": [
        {"name": "Shop found", "event_type": "results_returned", "trust": "judged", "proof": "results recorded", "window_days": 1},
        {"name": "Demo requested", "event_type": "demo_requested", "trust": "verified", "proof": "request arrives in the sales inbox", "window_days": 7},
        {"name": "Pilot signed", "event_type": "pilot_signed", "trust": "judged", "proof": "signed order form named in the CRM", "window_days": 30, "is_success": True}]}))
else:
    sys.exit(1)
"""
PORT = 8861
BASE = "http://127.0.0.1:%d" % PORT


def req(method, path, body=None, headers=None, raw=False):
    h = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["content-type"] = "application/json"
    r = urllib.request.Request(BASE + path, data=data, headers=h, method=method)
    try:
        resp = urllib.request.urlopen(r, timeout=60)
        b = resp.read()
        return resp.status, dict(resp.headers), (b if raw else json.loads(b))
    except urllib.error.HTTPError as e:
        b = e.read()
        try:
            return e.code, dict(e.headers), json.loads(b)
        except ValueError:
            return e.code, dict(e.headers), b


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        stub = os.path.join(cls.tmp, "claude_stub.py")
        open(stub, "w").write(STUB)
        os.chmod(stub, 0o700)
        cls.env = dict(os.environ, YIELD_VAR=cls.tmp, YIELD_PORT=str(PORT), YIELD_CLAUDE_BIN=stub)
        cls.key = subprocess.check_output([sys.executable, "server.py", "--issue-key", "tester", "--cap", "50", "--name", "Tester",
                                           "--purpose", "test"], cwd=ROOT, env=cls.env, text=True).strip()
        cls.proc = subprocess.Popen([sys.executable, "-u", "server.py"], cwd=ROOT, env=cls.env, stdout=subprocess.DEVNULL)
        for _ in range(120):
            try:
                st, _, m = req("GET", "/healthz", raw=True)
                if st == 200:
                    break
            except Exception:
                time.sleep(0.5)
        code = open(os.path.join(cls.tmp, "access_code.txt")).read().strip()
        r = urllib.request.Request(BASE + "/login", data=("code=" + code).encode(), method="POST")
        op = urllib.request.build_opener(type("NR", (urllib.request.HTTPRedirectHandler,), {"redirect_request": lambda *a, **k: None}))
        try:
            op.open(r)
        except urllib.error.HTTPError as e:
            cls.cookie = e.headers["Set-Cookie"].split(";")[0]
        for _ in range(120):
            st, _, m = req("GET", "/api/mode", headers={"Cookie": cls.cookie})
            if m.get("index_ready"):
                break
            time.sleep(1)
        cls.H = {"x-yield-key": cls.key}
        cls.C = {"Cookie": cls.cookie}

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(10)

    def test_00_auth(self):
        self.assertEqual(req("GET", "/api/overview")[0], 401)
        self.assertEqual(req("POST", "/gw/crustdata/company/search", {}, {"x-yield-key": "bad"})[0], 401)
        m = req("GET", "/api/mode", headers=self.C)[2]
        self.assertEqual(m["mode"], "replay")
        self.assertGreater(m["recorded_companies"], 100)

    def test_10_flow(self):
        H = dict(self.H, **{"x-yield-run": "run_t1", "x-yield-step": "find CNC shops in India"})
        st, hd, r = req("POST", "/gw/crustdata/company/search",
                        {"filters": {"field": "locations.country", "type": "in", "value": ["IND"]}, "search": {"query": "cnc machining"},
                         "limit": 500}, H)
        self.assertEqual(st, 200)
        self.assertLessEqual(len(r["companies"]), 25)
        self.assertGreater(len(r["companies"]), 0)
        qid = hd["x-yield-query-id"]
        d = req("GET", "/api/query/" + qid, headers=self.C)[2]
        self.assertEqual(d["intent_source"], "declared")
        self.assertGreater(len(d["entities"]), 0)
        self.assertEqual(d["mode"], "replay")
        ent = next(e for e in d["entities"] if e["domain"])
        # unused/in-progress verdict, then outcome
        qs = req("GET", "/api/queries?agent=tester", headers=self.C)[2]
        self.assertEqual(next(q for q in qs if q["query_id"] == qid)["verdict"], "In progress")
        st, _, ev = req("POST", "/v1/events", {"domain": ent["domain"], "type": "replied", "event_id": "ext-1", "simulated": True}, self.H)
        self.assertEqual(ev["query_id"], qid)
        self.assertEqual(ev["match_method"], "domain")
        again = req("POST", "/v1/events", {"domain": ent["domain"], "type": "replied", "event_id": "ext-1"}, self.H)[2]
        self.assertTrue(again.get("duplicate"))
        qs = req("GET", "/api/queries?agent=tester", headers=self.C)[2]
        q = next(q for q in qs if q["query_id"] == qid)
        self.assertEqual(q["outcomes"]["replied"], 1)
        self.assertIn(q["verdict"], ("Paid off", "Expensive"))
        # empty search -> Wasted
        _, hd2, r2 = req("POST", "/gw/crustdata/company/search", {"filters": {"field": "locations.country", "type": "in", "value": ["ZZZ"]}}, H)
        q2 = req("GET", "/api/query/" + hd2["x-yield-query-id"], headers=self.C)[2]
        self.assertEqual(q2["verdict"], "Wasted")
        self.assertEqual(req("GET", "/api/run/run_t1", headers=self.C)[2]["run_id"], "run_t1")

    def test_20_goals_unassigned(self):
        g = req("POST", "/api/goals", {"title": "Book UK CNC meetings", "success_metric": "meeting_booked", "target": 2}, self.C)[2]
        gid = g["goal_id"]
        self.assertTrue(gid.startswith("g_"))
        self.assertTrue(any(x["goal_id"] == gid for x in req("GET", "/api/goals", headers=self.H)[2]))
        # run attached to goal -> query inherits
        rid = req("POST", "/v1/runs", {"goal": "uk cnc", "goal_id": gid}, self.H)[2]["run_id"]
        _, hd, _ = req("POST", "/gw/crustdata/company/search", {"limit": 3}, dict(self.H, **{"x-yield-run": rid}))
        q1 = hd["x-yield-query-id"]
        self.assertEqual(req("GET", "/api/query/" + q1, headers=self.C)[2]["goal_id"], gid)
        # no goal -> unassigned
        _, hd, _ = req("POST", "/gw/crustdata/company/search", {"limit": 3}, self.H)
        q2 = hd["x-yield-query-id"]
        un = [x["query_id"] for x in req("GET", "/api/unassigned", headers=self.C)[2]["queries"]]
        self.assertIn(q2, un)
        self.assertNotIn(q1, un)
        a = req("POST", "/api/query/%s/assign" % q2, {"goal_id": gid}, self.C)[2]
        self.assertEqual(a["goal_id"], gid)
        self.assertEqual(a["intent_source"], "human")
        self.assertNotIn(q2, [x["query_id"] for x in req("GET", "/api/unassigned", headers=self.C)[2]["queries"]])
        # exploration + new goal
        _, hd, _ = req("POST", "/gw/crustdata/company/search", {"limit": 2}, self.H)
        q3 = hd["x-yield-query-id"]
        req("POST", "/api/query/%s/assign" % q3, {"exploration": True}, self.C)
        self.assertNotIn(q3, [x["query_id"] for x in req("GET", "/api/unassigned", headers=self.C)[2]["queries"]])
        # progress
        req("POST", "/v1/events", {"query_id": q1, "type": "meeting_booked", "simulated": True}, self.H)
        d = req("GET", "/api/goal/" + gid, headers=self.C)[2]
        self.assertEqual(d["goal"]["progress"]["done"], 1)
        self.assertEqual(d["progress"]["outcomes"], 1)
        self.assertEqual(d["progress"]["pct"], 50)
        self.assertEqual(d["progress"]["searches"], 2)

    def _names(self, qid):
        return {e["name"] for e in req("GET", "/api/query/" + qid, headers=self.C)[2]["entities"]}

    def test_25_strict_filters(self):
        def co(country, **kw):
            body = dict({"filters": {"country": country}, "search": {"query": "accounting firm"}, "limit": 25}, **kw)
            st, hd, r = req("POST", "/gw/crustdata/company/search", body, self.H)
            return hd["x-yield-query-id"], r["companies"]
        qa, a = co("United Arab Emirates")
        qs, s = co("Singapore")
        self.assertTrue(a and s)
        self.assertEqual({c["locations"]["country"] for c in a}, {"ARE"})
        self.assertEqual({c["locations"]["country"] for c in s}, {"SGP"})
        self.assertFalse(self._names(qa) & self._names(qs))
        self.assertEqual(co("Atlantis")[1], [])
        # person search from a CNC query returns only people at those companies
        st, hd, r = req("POST", "/gw/crustdata/company/search",
                        {"filters": {"country": "India"}, "search": {"query": "cnc machining"}, "limit": 25}, self.H)
        cq = hd["x-yield-query-id"]
        cnames = self._names(cq)
        st, hd, r = req("POST", "/gw/crustdata/person/search", {"yield_from_query_id": cq, "filters": {"title": ["owner", "FOUNDER", "director", "manager"]}}, self.H)
        pq = hd["x-yield-query-id"]
        people = req("GET", "/api/query/" + pq, headers=self.C)[2]
        self.assertEqual(people["parent_query_id"], cq)
        for e in people["entities"]:
            self.assertIn(e["company"], cnames)
        # nonsense industry -> zero, no fallback
        _, _, r = req("POST", "/gw/crustdata/person/search", {"filters": {"title": ["owner"], "industry": "zzzqqq"}}, self.H)
        self.assertEqual(r["profiles"], [])
        # MCP friendly params build real filters
        sys.path.insert(0, ROOT)
        import mcp_yield
        b = mcp_yield.build_body("company/search", {"query": "cnc", "countries": ["United Kingdom"], "min_staff": 5})
        self.assertEqual(b["filters"]["conditions"][0]["value"], ["GBR"])

    def test_27_chain_rollup_and_summary(self):
        st, hd, r = req("POST", "/gw/crustdata/company/search",
                        {"filters": {"country": "India"}, "search": {"query": "cnc machining"}, "limit": 25}, dict(self.H, **{"x-yield-step": "CNC owners India"}))
        root = hd["x-yield-query-id"]
        st, hd, r = req("POST", "/gw/crustdata/person/search", {"yield_from_query_id": root, "filters": {"title": ["owner", "director", "founder", "ceo"]}}, self.H)
        pq = hd["x-yield-query-id"]
        ents = req("GET", "/api/query/" + pq, headers=self.C)[2]["entities"]
        self.assertTrue(ents)
        d = req("GET", "/api/query/" + pq, headers=self.C)[2]
        self.assertEqual(d["root_query_id"], root)
        # a meeting booked on the leaf must roll up to the root search
        req("POST", "/v1/events", {"query_id": pq, "lead_id": ents[0]["lead_id"], "type": "meeting_booked", "simulated": True}, self.H)
        rootrow = next(q for q in req("GET", "/api/queries?agent=tester", headers=self.C)[2] if q["query_id"] == root)
        self.assertEqual(rootrow["outcomes"]["meeting_booked"], 1)
        self.assertEqual(rootrow["verdict"], "Paid off")      # legacy per-search verdict
        ch = req("GET", "/api/chains?limit=2000", headers=self.C)[2]
        c = next(x for x in ch if x["root_query_id"] == root)
        self.assertEqual(c["meetings"], 1)
        self.assertEqual(c["verdict"], "No job")              # v3: no job, so nothing to judge it against
        self.assertTrue(c["simulated_outcomes"])
        self.assertEqual(len(c["steps"]), 2)
        self.assertEqual(c["steps"][0]["what"], "CNC owners India")
        self.assertGreater(c["credits"], 0)
        cd = req("GET", "/api/chain/" + root, headers=self.C)[2]
        self.assertTrue(cd["steps"][1]["entities"])
        self.assertEqual(cd["events"][0]["match_method"], "query_id")
        s = req("GET", "/api/summary", headers=self.C)[2]
        self.assertIn("waiting window", s["headline"])
        self.assertGreaterEqual(s["meetings"], 1)
        self.assertNotIn("credits_balance", req("GET", "/api/overview", headers=self.C)[2])
        for k in ("credits_spent", "emails_found", "best", "worst", "by_goal", "unassigned_count", "wasted_credits"):
            self.assertIn(k, s)
        # none-goal filter works
        self.assertTrue(any(x["root_query_id"] == root for x in req("GET", "/api/chains?goal=none&limit=2000", headers=self.C)[2]))

    def test_30_cap(self):
        k = subprocess.check_output([sys.executable, "server.py", "--issue-key", "poor", "--cap", "0.1"], cwd=ROOT, env=self.env, text=True).strip()
        st, _, r = req("POST", "/gw/crustdata/person/search", {"limit": 25}, {"x-yield-key": k})
        self.assertEqual(st, 402)

    def test_40_mcp(self):
        env = dict(self.env, YIELD_URL=BASE, YIELD_KEY=self.key)
        p = subprocess.Popen([sys.executable, "mcp_yield.py"], cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

        def rpc(i, method, params=None):
            p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}) + "\n")
            p.stdin.flush()
            return json.loads(p.stdout.readline())
        self.assertEqual(rpc(1, "initialize", {})["result"]["protocolVersion"], "2025-06-18")
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        names = [t["name"] for t in rpc(2, "tools/list")["result"]["tools"]]
        self.assertIn("yield_list_goals", names)
        self.assertIn("yield_start_job", names)
        self.assertIn("yield_checkpoint", names)
        self.assertIn("crustdata_person_search", names)
        out = rpc(3, "tools/call", {"name": "crustdata_company_search", "arguments": {"filters": {"field": "locations.country", "type": "in", "value": ["IND"]}, "limit": 5, "step": "mcp test"}})
        res = json.loads(out["result"]["content"][0]["text"])
        self.assertTrue(res["query_id"].startswith("q_"))
        self.assertLessEqual(len(res["results"]), 5)
        self.assertIn("lead_id", res["results"][0])
        gl = json.loads(rpc(4, "tools/call", {"name": "yield_list_goals"})["result"]["content"][0]["text"])
        self.assertIn("goals", gl)
        sj = json.loads(rpc(5, "tools/call", {"name": "yield_start_job", "arguments": {"task": "Sign pilots with CNC shops"}})["result"]["content"][0]["text"])
        self.assertTrue(sj["job_id"].startswith("g_"))
        self.assertEqual(sj["drafted_by"], "agent")
        self.assertEqual(sj["checkpoints"][-1]["event_type"], "pilot_signed")
        out = rpc(6, "tools/call", {"name": "crustdata_company_search", "arguments": {"filters": {"field": "locations.country", "type": "in", "value": ["IND"]}, "limit": 3}})
        qid = json.loads(out["result"]["content"][0]["text"])["query_id"]
        self.assertEqual(req("GET", "/api/query/" + qid, headers=self.C)[2]["goal_id"], sj["job_id"])   # job carried automatically
        p.stdin.close()
        p.wait(10)

    def test_50_intent_worker(self):
        # worker is async; a query without a step eventually gets an intent (inferred by haiku or heuristic fallback)
        _, hd, _ = req("POST", "/gw/crustdata/company/search", {"limit": 2, "filters": {"field": "locations.country", "type": "in", "value": ["GBR"]}}, self.H)
        qid = hd["x-yield-query-id"]
        for _ in range(100):
            d = req("GET", "/api/query/" + qid, headers=self.C)[2]
            if d.get("intent"):
                break
            time.sleep(1)
        self.assertTrue(d.get("intent"))
        self.assertEqual(d["intent_source"], "inferred")

    def test_60_job_end_to_end(self):
        """draft (claude stubbed) -> lock -> search with x-yield-job -> custom checkpoint hit -> job progress"""
        st, _, d = req("POST", "/api/jobs/draft", {"task": "Sign pilots with CNC shops in India"}, self.C)
        self.assertEqual(st, 200)
        self.assertEqual(d["drafted_by"], "agent")
        self.assertEqual([c["event_type"] for c in d["checkpoints"]], ["results_returned", "demo_requested", "pilot_signed"])
        self.assertEqual(sum(1 for c in d["checkpoints"] if c["is_success"]), 1)
        st, _, job = req("POST", "/api/jobs", {"title": d["title"], "task": "Sign pilots", "checkpoints": d["checkpoints"],
                                                "drafted_by": "agent", "target": 2}, self.C)
        self.assertEqual(st, 200)
        jid = job["job_id"]
        self.assertEqual(job["drafted_by"], "agent")
        self.assertTrue(all(c["proof"] for c in job["checkpoints"]))
        # locked
        self.assertEqual(req("POST", "/api/job/%s/checkpoints" % jid, {"checkpoints": []}, self.C)[0], 409)
        # a search carrying x-yield-job is attached to the job and earns the derived first checkpoint
        st, hd, r = req("POST", "/gw/crustdata/company/search", {"filters": {"field": "locations.country", "type": "in", "value": ["IND"]},
                                                                  "search": {"query": "cnc machining"}, "limit": 5},
                        dict(self.H, **{"x-yield-job": jid, "x-yield-step": "CNC shops India"}))
        qid = hd["x-yield-query-id"]
        self.assertEqual(req("GET", "/api/query/" + qid, headers=self.C)[2]["goal_id"], jid)
        jv = next(j for j in req("GET", "/api/jobs", headers=self.C)[2] if j["job_id"] == jid)
        self.assertEqual(jv["checkpoints"][0]["reached"], 1)
        self.assertEqual(jv["success"]["reached"], 0)
        # custom checkpoint with evidence found in the recorded results -> judged, counted
        ent = req("GET", "/api/query/" + qid, headers=self.C)[2]["entities"][0]
        st, _, r = req("POST", "/v1/checkpoint", {"job_id": jid, "checkpoint": "Pilot signed", "lead_id": ent["lead_id"], "evidence": ent["name"]}, self.H)
        self.assertEqual(st, 200, r)
        self.assertEqual(r["trust"], "judged")
        self.assertTrue(r["counted"])
        # evidence-free claim by an agent is 'self' and never counted
        ent2 = req("GET", "/api/query/" + qid, headers=self.C)[2]["entities"][1]
        r2 = req("POST", "/v1/checkpoint", {"job_id": jid, "checkpoint": "Pilot signed", "lead_id": ent2["lead_id"]}, self.H)[2]
        self.assertEqual(r2["trust"], "self")
        self.assertFalse(r2["counted"])
        jv = next(j for j in req("GET", "/api/jobs", headers=self.C)[2] if j["job_id"] == jid)
        self.assertEqual(jv["success"]["reached"], 1.0)
        self.assertEqual(jv["success"]["target"], 2)
        succ = jv["checkpoints"][-1]
        self.assertEqual((succ["reached"], succ["counted"]), (1, 1))     # the self claim is shown only on a different chain count if any
        ch = next(c for c in req("GET", "/api/chains?job=" + jid, headers=self.C)[2] if c["root_query_id"] == qid)
        self.assertEqual(ch["verdict"], "Paid off")
        self.assertEqual(ch["job_id"], jid)
        # a custom event type posted through /v1/events (cookie = outside system, verified) is accepted too
        st, _, e = req("POST", "/v1/events", {"query_id": qid, "lead_id": ent["lead_id"], "type": "demo_requested"}, self.C)
        self.assertEqual(st, 200)
        jv = next(j for j in req("GET", "/api/jobs", headers=self.C)[2] if j["job_id"] == jid)
        self.assertEqual(jv["checkpoints"][1]["counted"], 1)
        self.assertEqual(req("POST", "/v1/events", {"type": "Not A Slug!"}, self.H)[0], 400)
        self.assertEqual(req("GET", "/api/jobs?history=0", headers=self.C)[0], 200)
        for p in ("/api/trend", "/api/learned", "/api/templates", "/api/job/" + jid, "/api/summary"):
            self.assertEqual(req("GET", p, headers=self.C)[0], 200, p)


class U(unittest.TestCase):
    """ledger-level rules, run in-process against an isolated DB"""
    @classmethod
    def setUpClass(cls):
        import ledger
        cls.L = ledger
        ledger.init()
        cls.n = 0

    def mk(self, job, root, ts, leads=(), agent="a", country="USA", sim=0, results=5):
        L = self.L
        L.write("INSERT INTO queries(query_id,agent_id,run_id,step,parent_query_id,endpoint,mode,request_json,status_code,result_count,credits_est,"
                "latency_ms,created_at,goal_id,intent,root_query_id,simulated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (root, agent, None, "s", None, "person/contact/enrich", "replay",
                 json.dumps({"filters": {"field": "locations.country", "type": "in", "value": [country]}}), 200, results, 10.0, 1, ts, job, "s", root, sim))
        for ld in leads:
            L.write("INSERT OR IGNORE INTO entities VALUES(?,?,?,?,?,?,?,?,?,?)", (ld, root, "contact", "N " + ld, "Co", "d.example", ld + "@d.example", "", "", country))

    def ev(self, ts, lead, typ, trust, sim=0, qid=None):
        U.n += 1
        self.L.write("INSERT INTO events(event_id,ts,agent_id,run_id,query_id,lead_id,type,detail_json,simulated,match_method,trust) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                     ("evt%d" % U.n, ts, "a", None, qid, lead, typ, "{}", sim, "t", trust))

    def hits(self, typ, lead):
        return self.L.rows("SELECT h.* FROM checkpoint_hits h JOIN checkpoints c USING(checkpoint_id) WHERE c.event_type=? AND h.lead_id=? "
                           "ORDER BY h.root_query_id", (typ, lead))

    def test_credit_rule_shared_lead_split(self):
        L = self.L
        g = L.create_job("credit rule job", "outbound email to shops", template="outbound-sales")["goal_id"]
        now = time.time()
        self.mk(g, "q_aaaaaaaa01", now - 3 * 86400, ["lx"])
        self.mk(g, "q_aaaaaaaa02", now - 2 * 86400, ["lx"])
        self.mk(g, "q_aaaaaaaa03", now - 2 * 86400, ["ly"])
        self.ev(now - 86400, "lx", "meeting_booked", "verified")
        self.ev(now - 86400, "ly", "meeting_booked", "verified")
        L.recompute_hits()
        hx = self.hits("meeting_booked", "lx")
        self.assertEqual([(h["root_query_id"], h["share"], h["counted"]) for h in hx],
                         [("q_aaaaaaaa01", 0.5, 1), ("q_aaaaaaaa02", 0.5, 1)])
        self.assertEqual([(h["root_query_id"], h["share"]) for h in self.hits("meeting_booked", "ly")], [("q_aaaaaaaa03", 1.0)])
        L._MC.clear()
        ch = {c["root_query_id"]: c for c in L.model()["chains"]}
        self.assertEqual(ch["q_aaaaaaaa01"]["success_weight"], 0.5)
        self.assertEqual(ch["q_aaaaaaaa03"]["success_weight"], 1.0)
        # an event that predates the search does not credit it ("first returned" rule)
        self.ev(now - 10 * 86400, "ly", "replied", "verified")
        L.recompute_hits()
        self.assertEqual([h for h in self.hits("replied", "ly") if not h["event_id"].startswith("inh:")], [])  # only an implied hit remains
        # idempotent
        n1 = L.one("SELECT COUNT(*) n FROM checkpoint_hits")["n"]
        L.recompute_hits()
        self.assertEqual(L.one("SELECT COUNT(*) n FROM checkpoint_hits")["n"], n1)

    def test_self_hits_not_counted(self):
        L = self.L
        g = L.create_job("self job", "outbound", template="outbound-sales")["goal_id"]
        now = time.time()
        self.mk(g, "q_bbbbbbbb01", now - 2 * 86400, ["lz"])
        self.ev(now - 3600, "lz", "meeting_booked", "self")
        L.recompute_hits(goal_id=g)
        h = self.hits("meeting_booked", "lz")
        self.assertEqual(len(h), 1)
        self.assertEqual(h[0]["counted"], 0)
        L._MC.clear()
        c = next(c for c in L.model()["chains"] if c["root_query_id"] == "q_bbbbbbbb01")
        self.assertEqual(c["success_weight"], 0)
        self.assertTrue(c["checkpoints"][-1]["reached"])            # shown ...
        self.assertFalse(c["checkpoints"][-1]["counted"])           # ... never counted
        self.assertNotEqual(c["verdict"], "Paid off")
        # judged evidence on a verified-only checkpoint also does not count
        self.ev(now - 3600, "lz", "replied", "judged")
        L.recompute_hits(goal_id=g)
        self.assertEqual(self.hits("replied", "lz")[0]["counted"], 0)

    def test_verdict_by_window(self):
        L = self.L
        g = L.create_job("window job", "outbound", template="outbound-sales")["goal_id"]
        now = time.time()
        self.mk(g, "q_cccccccc01", now - 5 * 86400, ["w1"])         # open window, nothing yet
        self.mk(g, "q_cccccccc02", now - 40 * 86400, ["w2"])        # closed, nothing
        self.mk(g, "q_cccccccc03", now - 40 * 86400, ["w3"])        # closed, success
        self.mk(g, "q_cccccccc04", now - 5 * 86400, ["w4"])         # open, a counted reply
        self.mk(g, "q_cccccccc05", now - 5 * 86400, ["w5"], results=0)
        self.ev(now - 35 * 86400, "w3", "meeting_booked", "verified")
        self.ev(now - 2 * 86400, "w4", "replied", "verified")
        L.recompute_hits(goal_id=g)
        L._MC.clear()
        v = {c["root_query_id"]: c for c in L.model()["chains"]}
        self.assertEqual(v["q_cccccccc01"]["verdict"], "Maturing")
        self.assertEqual(v["q_cccccccc01"]["maturity"]["days_left"], 25)
        self.assertEqual(v["q_cccccccc02"]["verdict"], "Didn't pay off")
        self.assertEqual(v["q_cccccccc03"]["verdict"], "Paid off")
        self.assertEqual(v["q_cccccccc04"]["verdict"], "On track")
        self.assertEqual(v["q_cccccccc05"]["verdict"], "Wasted")
        self.assertNotEqual(v["q_cccccccc01"]["verdict"], "Wasted")   # an open window is never 'Wasted' or 'Didn't pay off'

    def test_wilson_and_status(self):
        L = self.L
        lo, hi = L.wilson(5, 10)
        self.assertAlmostEqual(lo, 0.312, places=2)
        self.assertAlmostEqual(hi, 0.688, places=2)
        self.assertEqual(L.wilson(0, 0), (0.0, 1.0))
        lo0, hi0 = L.wilson(0, 20)
        self.assertAlmostEqual(lo0, 0.0, places=6)
        self.assertLess(hi0, 0.2)
        self.assertEqual(L.segment_status(7, 5), "learning")      # fewer than 8 matured
        self.assertEqual(L.segment_status(40, 2), "learning")     # fewer than 3 successes
        self.assertEqual(L.segment_status(8, 3), "confident")

    def test_history_switch_excludes_simulated(self):
        L = self.L
        g = L.create_job("sim job", "outbound", template="outbound-sales", simulated=1)["goal_id"]
        now = time.time()
        self.mk(g, "q_dddddddd01", now - 50 * 86400, ["s1"], sim=1)
        self.ev(now - 45 * 86400, "s1", "meeting_booked", "verified", sim=1)
        L.recompute_hits(goal_id=g)
        try:
            L.set_hist(True)
            L._MC.clear()
            self.assertIn("q_dddddddd01", [c["root_query_id"] for c in L.model()["chains"]])
            self.assertTrue(any(j["goal_id"] == g for j in L.jobs_list()))
            L.set_hist(False)
            L._MC.clear()
            self.assertNotIn("q_dddddddd01", [c["root_query_id"] for c in L.model()["chains"]])
            self.assertFalse(any(j["goal_id"] == g for j in L.jobs_list()))
            self.assertNotIn("q_dddddddd01", [q["query_id"] for q in L.query_rows("", (), 500)])
        finally:
            L.set_hist(True)
            L._MC.clear()

    def test_draft_fallback_without_claude(self):
        import server
        old = server.CLAUDE_BIN
        server.CLAUDE_BIN = "/nonexistent/claude"
        try:
            d = server.draft_job("Hire two senior backend engineers and get them through interviews")
            self.assertEqual(d["drafted_by"], "template")
            self.assertEqual(d["template"], "recruiting")
            self.assertTrue(3 <= len(d["checkpoints"]) <= 7)
            self.assertEqual(sum(1 for c in d["checkpoints"] if c["is_success"]), 1)
            self.assertTrue(all(c["proof"] for c in d["checkpoints"]))
            self.assertIsNone(server.draft_job("anything", allow_template=False))
        finally:
            server.CLAUDE_BIN = old

    def test_normalize_checkpoints_clamps(self):
        L = self.L
        raw = [{"name": "n%d" % i, "event_type": "Custom Thing %d" % i, "trust": "bogus", "window_days": 9999, "is_success": True} for i in range(9)]
        out = L.normalize_checkpoints(raw)
        self.assertEqual(len(out), 7)
        self.assertEqual(sum(1 for c in out if c["is_success"]), 1)
        self.assertEqual(out[0]["event_type"], "custom_thing_0")
        self.assertEqual(out[0]["trust"], "judged")
        self.assertEqual(out[0]["window_days"], 365.0)
        self.assertIsNone(L.normalize_checkpoints([{"name": "only one", "event_type": "x1"}]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
