#!/usr/bin/env python3
"""Import today's REAL lead-gen run (recorded raw files + logs) into the Yield ledger. Read-only on sources; idempotent."""
import glob, json, os, re, secrets, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.umask(0o077)
import ledger as L

ROOT = "/home/azureuser/assistant/workspace/conversations/C0CNE086Q5U_1797660393.880459"
OUT = ROOT + "/out"
AGENT = "leadgen-pipeline"
G_A = "Find named decision-maker emails for OrgComputers outreach"
G_B = "Find physical-data buyers"
T0 = 1797663000.0  # 2026-12-19 06:50 UTC
SPAN = 5400.0      # to 08:20 UTC
GENERIC = {"info", "contact", "sales", "support", "hello", "admin", "office", "mail", "enquiry", "enquiries", "inquiry", "team",
           "help", "service", "services", "accounts", "billing", "hr", "careers", "jobs", "press", "marketing", "noreply", "no-reply",
           "customercare", "care", "reception", "general", "webmaster", "export", "orders", "booking", "bookings", "feedback"}
TOPIC = {"cnc": "CNC machining shops", "customs": "customs brokers", "medbill": "medical billing companies", "distrib": "distributors",
         "patent": "patent and IP firms", "mep": "MEP engineering firms", "3pl": "3PL logistics providers",
         "salesagency": "sales agencies", "mktagency": "marketing agencies", "recruit": "recruitment firms",
         "bookkeep": "bookkeeping firms", "taxprep": "tax preparers", "lawfirm": "small law firms", "immig": "immigration consultants",
         "insbroker": "insurance brokers", "realestate": "real estate agencies", "propmgmt": "property managers",
         "mortgage": "mortgage brokers", "construct": "construction firms", "electrical": "electrical contractors",
         "hvac": "HVAC contractors", "solar": "solar installers", "dental": "dental clinics", "clinic": "clinics",
         "diagnostic": "diagnostic labs", "pharmacy": "pharmacies", "vet": "veterinary clinics", "travel": "travel agencies",
         "events": "event companies", "hotel": "hotels", "restaurant": "restaurants", "ecom": "e-commerce businesses",
         "fooddist": "food distributors", "autodealer": "car dealerships", "autoparts": "auto parts suppliers",
         "printing": "printing companies", "plastics": "plastics manufacturers", "textile": "textile makers",
         "furniture": "furniture makers", "chemicals": "chemical companies", "steel": "steel traders", "trading": "trading companies",
         "trucking": "trucking companies", "courier": "courier companies", "security": "security firms",
         "facility": "facility management firms", "edu": "education providers", "training": "training companies",
         "msp": "managed IT service providers", "bpo": "BPO companies", "translate": "translation agencies",
         "interior": "interior design firms", "agri": "agriculture businesses", "jewel": "jewellers", "saas": "SaaS companies",
         "nonprofit": "nonprofits", "staffing_ops": "staffing companies", "agrirobot": "agricultural robotics companies",
         "av": "autonomous vehicle companies", "datavendor": "AI data vendors", "drone": "drone companies",
         "humanoid": "humanoid robot companies", "manip": "robot manipulation companies", "videoai": "video AI companies",
         "warehouse": "warehouse robotics companies", "worldmodel": "world-model companies"}
CTRY = {"IND": "India", "USA": "the US", "US": "the US", "GBR": "the UK", "DEU": "Germany", "ARE": "the UAE", "SGP": "Singapore",
        "CAN": "Canada", "AUS": "Australia", "NLD": "the Netherlands", "ROW": "the rest of the world", "ALL": "worldwide"}


def generic(e):
    lp = e.split("@")[0].lower()
    return lp in GENERIC or lp.rstrip("0123456789") in GENERIC


def best_email(ct):
    cands = []
    for m in ct.get("matches") or []:
        for be in (((m.get("person_data") or {}).get("contact") or {}).get("business_emails") or []):
            e, st = (be.get("email") or "").strip(), (be.get("status") or "").lower()
            if e and not generic(e) and st not in ("invalid", "undeliverable", "bounced"):
                cands.append((0 if st == "verified" else 1, e))
    return sorted(cands)[0][1] if cands else None


def parse_logs():
    res = {}
    for f in ("parallel.log", "parallel2.log", "buyers.log"):
        p = os.path.join(ROOT, f)
        if not os.path.exists(p):
            continue
        for line in open(p, errors="ignore"):
            m = re.match(r"\[(\w+)\] (\d+) rows, (\d+) with a named work email.*credits est (\d+)", line)
            if m:
                res[m.group(1)] = {"rows": int(m.group(2)), "named": int(m.group(3)), "credits": float(m.group(4))}
    # repair.log: enrichment re-run after a credit-cap stop; lines carry no lane tag, only the csv path
    p = os.path.join(ROOT, "repair.log")
    if os.path.exists(p):
        for line in open(p, errors="ignore"):
            m = re.match(r"(\d+) rows, (\d+) with a named work email -> out/lanes/(\w+)\.csv.*credits est (\d+)", line)
            if m and m.group(3) in res:
                res[m.group(3)]["credits"] += float(m.group(4))
                res[m.group(3)]["named"] = int(m.group(2))
                res[m.group(3)]["enriched"] = True
    return res


def intent_for(lane):
    parts = lane.split("_")
    cc = parts[-1]
    topic = "_".join(parts[1:-1])
    if topic == "hiringdata":
        return "Find who owns data and partnerships at companies hiring for robot-data roles"
    return "Find owners and senior decision-makers of %s in %s" % (TOPIC.get(topic, topic.replace("_", " ")), CTRY.get(cc, cc))


def ensure_goal(title, target):
    g = L.one("SELECT goal_id FROM goals WHERE title=?", (title,))
    if g:
        return g["goal_id"]
    gid = "g_" + secrets.token_hex(4)
    L.write("INSERT INTO goals(goal_id,title,success_metric,target,owner,status,created_at) VALUES(?,?,?,?,?,?,?)", (gid, title, "email_found", target, "import", "open", T0))
    L.migrate_goals_v3()
    return gid


def main():
    L.init()
    if not L.one("SELECT 1 x FROM agents WHERE agent_id=?", (AGENT,)):
        L.write("INSERT INTO agents(agent_id,display_name,owner,purpose,created_at) VALUES(?,?,?,?,?)", (AGENT, "Lead-gen pipeline", "", "Bulk lead searches run on Dec 19", T0))
    ga, gb = ensure_goal(G_A, 500), ensure_goal(G_B, 200)
    logs = parse_logs()
    files = [f for f in glob.glob(OUT + "/lanes/*_raw.jsonl") if not any(x in os.path.basename(f) for x in ("jobhunt", "startups", "avoca", "test"))]
    lanes = sorted((os.path.basename(f)[:-len("_raw.jsonl")], f) for f in files)
    lanes = [(n, f) for n, f in lanes if n in logs] or lanes
    done_lanes = skipped = 0
    tot = {"credits": 0.0, "emails": 0}
    mism = []
    for i, (lane, f) in enumerate(lanes):
        rid = "run_import_" + lane
        if L.one("SELECT 1 x FROM runs WHERE run_id=?", (rid,)):
            skipped += 1
            continue
        recs = []
        for line in open(f, encoding="utf-8"):
            try:
                recs.append(json.loads(line))
            except ValueError:
                pass
        companies = [r["company"] for r in recs if r.get("company")]
        people = [p for r in recs for p in r.get("people") or []]
        contacts = [c for r in recs for c in r.get("contacts") or []]
        jobs = [j for r in recs for j in r.get("jobs") or []]
        hiring = lane == "300_hiringdata_ALL"
        if not (companies or jobs):
            continue
        spec = {}
        sp = ROOT + "/specs/lanes/%s.json" % lane
        if os.path.exists(sp):
            spec = json.load(open(sp))
        # person lookup by profile url
        pinfo = {}
        for p in people:
            u = (((p.get("social_handles") or {}).get("professional_network_identifier") or {}).get("profile_url") or "").lower()
            if u:
                cur = (((p.get("experience") or {}).get("employment_details") or {}).get("current") or [{}])
                cur = cur[0] if cur else {}
                bp = p.get("basic_profile") or {}
                pinfo[u] = (bp.get("name") or "", cur.get("name") or "", L.host_of(cur.get("company_website")),
                            bp.get("current_title") or "", (bp.get("location") or {}).get("country") or "")
        # trimmed contacts: best non-generic email only
        tc = []
        for ct in contacts:
            e = best_email(ct)
            tc.append({"matched_on": ct.get("matched_on"), "matches": [{"person_data": {"contact": {"business_emails": [{"email": e}] if e else []}}}]})
        ents1 = L.extract_entities("job/search" if hiring else "company/search",
                                   {"job_listings": jobs} if hiring else {"companies": companies})
        ents2 = L.extract_entities("person/search", {"profiles": people})
        ents3 = L.extract_entities("person/contact/enrich", tc, lambda u: pinfo.get((u or "").lower()))
        n1 = len(jobs) if hiring else len(companies)
        steps = [("job/search" if hiring else "company/search", n1, ents1, 0.03 * n1)]
        if people:
            steps.append(("person/search", len(people), ents2, 1.0 * len(companies or jobs)))
        if people and contacts:
            steps.append(("person/contact/enrich", len([1 for c in contacts]), ents3, 1.0 * len(contacts)))
        lg = logs.get(lane)
        logged = lg["credits"] if lg else sum(s[3] for s in steps)
        if lg and lg["named"] == 0 and contacts and not lg.get("enriched"):
            logged += 1.0 * len(contacts)  # emails were added later by enrich_fix.py; its 1 credit/profile was never logged
        wsum = sum(s[3] for s in steps) or 1
        t_lane = T0 + (i / max(1, len(lanes))) * SPAN
        goal = gb if lane.startswith("300_") else ga
        intent = intent_for(lane)
        what = [intent, "Find the owners and senior decision-makers at those companies", "Get work emails for those people"]
        L.write("INSERT INTO runs(run_id,agent_id,goal,started_at,ended_at,status,goal_id) VALUES(?,?,?,?,?,?,?)", (rid, AGENT, intent, t_lane, t_lane + 90, "done", goal))
        parent, root, spent = None, None, 0.0
        email_events = []
        for k, (ep, n, ents, w) in enumerate(steps):
            qid = "q_" + secrets.token_hex(5)
            root = root or qid
            cr = round(logged * w / wsum, 2) if k < len(steps) - 1 else round(logged - spent, 2)
            spent += cr
            ts = t_lane + k * 35 + (i % 7)
            if k == 0:
                body = {"filters": spec.get("filters") or {}, "limit": spec.get("max_rows", n)}
                if spec.get("search"):
                    body["search"] = spec["search"]
            elif ep == "person/search":
                ids = [c.get("crustdata_company_id") for c in companies if c.get("crustdata_company_id") is not None][:60]
                body = {"filters": {"op": "and", "conditions": [
                    {"field": "experience.employment_details.current.crustdata_company_id", "type": "in", "value": ids},
                    {"op": "or", "conditions": [{"field": "experience.employment_details.current.title", "type": "(.)", "value": t}
                                                for t in (spec.get("owner_titles") or ["Founder", "Owner", "CEO"])]}]}}
            else:
                body = {"professional_network_profile_urls": [c.get("matched_on") for c in contacts][:60],
                        "fields": ["contact.business_emails"]}
            res_n = len([e for e in ents if e["kind"] != "contact" or e["email"]]) if ep.endswith("enrich") else n
            with L.WLOCK:
                c = L.conn()
                c.execute("INSERT INTO queries(query_id,agent_id,run_id,step,parent_query_id,endpoint,mode,request_json,status_code,"
                          "result_count,credits_est,latency_ms,created_at,goal_id,intent,intent_source,intent_confidence,"
                          "infer_state,root_query_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (qid, AGENT, rid, what[k], parent, ep, "replay", json.dumps(body)[:20000], 200, res_n, cr,
                           900 + (n * 37) % 3000, ts, goal, what[k], "declared", 1.0, "skip", root))
                for e in ents:
                    c.execute("INSERT OR IGNORE INTO entities VALUES(?,?,?,?,?,?,?,?,?,?)",
                              (e["lead_id"], qid, e["kind"], e["name"], e["company"], e["domain"], e["email"], e["profile_url"],
                               e["title"], e["country"]))
                if k == 0:
                    for cp in companies:
                        if cp.get("crustdata_company_id") is not None:
                            c.execute("INSERT OR IGNORE INTO query_refs VALUES(?,?)", (qid, str(cp["crustdata_company_id"])))
                if ep.endswith("enrich"):
                    seen = set()
                    for e in ents:
                        if e["email"] and e["lead_id"] not in seen:
                            seen.add(e["lead_id"])
                            c.execute("INSERT INTO events(event_id,ts,agent_id,run_id,query_id,lead_id,type,detail_json,simulated,match_method,trust) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                                      ("ev_" + secrets.token_hex(6), ts + 4, AGENT, rid, qid, e["lead_id"], "email_found",
                                       json.dumps({"email": e["email"]}), 0, "query_id", "judged"))
                    tot["emails"] += len(seen)
                    if lg and abs(len(seen) - lg["named"]) > max(3, lg["named"] * 0.3):
                        mism.append((lane, len(seen), lg["named"]))
                c.commit()
            parent = qid
        tot["credits"] += logged
        done_lanes += 1
    print("imported lanes: %d (skipped existing %d); credits %.0f; emails_found events %d" % (done_lanes, skipped, tot["credits"], tot["emails"]))
    if mism:
        print("lanes where my email count differs from the log's 'named work email' count (name, mine, log):", mism[:10])


REAL_DROP = 9510 - 1561  # real Crustdata balance drop across the whole run window
NOTE = "calibrated to the real account balance drop"


def bot_estimates():
    """estimates of the other (non-lane) searches run in the same window: last 'credits est' per output csv."""
    est = {}
    for f in ("pipeline.log", "wide.log", "jobhunt.log", "queue.log"):
        p = os.path.join(ROOT, f)
        if os.path.exists(p):
            for line in open(p, errors="ignore"):
                m = re.search(r"-> (out/[^ /]+\.csv).*credits est (\d+)", line)
                if m:
                    est[m.group(1)] = float(m.group(2))
    return est


def calibrate():
    rows = L.rows("SELECT query_id, credits_est FROM queries WHERE run_id LIKE 'run_import_%' AND credits_note IS NULL")
    if not rows:
        return None
    imported = sum(r["credits_est"] for r in rows)
    factor = REAL_DROP / (imported + sum(bot_estimates().values()))
    if factor >= 1:
        factor = 1.0
    with L.WLOCK:
        c = L.conn()
        for r in rows:
            c.execute("UPDATE queries SET credits_est=?, credits_note=? WHERE query_id=?",
                      (round(r["credits_est"] * factor, 2), NOTE, r["query_id"]))
        c.commit()
    return factor, imported


if __name__ == "__main__":
    main()
    r = calibrate()
    if r:
        print("calibrated credits: factor %.3f (imported estimate was %.0f)" % r)
