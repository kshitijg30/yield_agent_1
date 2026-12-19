#!/usr/bin/env python3
"""Post clearly-simulated outcomes for drafted/sent leads. Deterministic seed."""
import json, random, sys, urllib.parse, urllib.request
from pathlib import Path
Y = Path(__file__).resolve().parent.parent
URL = "http://127.0.0.1:8840"
class NoRedir(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*a,**k): return None
def cookie():
    code=(Y/"var/access_code.txt").read_text().strip()
    try: r=urllib.request.build_opener(NoRedir).open(urllib.request.Request(URL+"/login",data=urllib.parse.urlencode({"code":code}).encode()))
    except urllib.error.HTTPError as e: r=e
    return r.headers.get("Set-Cookie","").split(";")[0]
ck=cookie()
def get(p): return json.load(urllib.request.urlopen(urllib.request.Request(URL+p,headers={"Cookie":ck})))
def post(p,b):
    req=urllib.request.Request(URL+p,data=json.dumps(b).encode(),headers={"Cookie":ck,"Content-Type":"application/json"})
    return urllib.request.urlopen(req).read()
rnd=random.Random(42)
qs=get("/api/queries?limit=500"); qs=qs.get("queries",qs) if isinstance(qs,dict) else qs
cands=[]
for q in qs:
    d=get("/api/query/"+q["query_id"])
    seen={}
    for e in d.get("events",[]):
        if e["type"] in ("email_drafted","email_sent") and e.get("lead_id"): seen[e["lead_id"]]=e
    for lid,e in sorted(seen.items()): cands.append((q["query_id"],lid,e))
cands.sort(key=lambda c:(c[0],c[1]))
def ev(c,t):
    post("/v1/events",{"run_id":c[2].get("run_id"),"query_id":c[0],"lead_id":c[1],"type":t,"simulated":True,"detail":{"source":"demo simulator"}})
plan={}
for c in cands:
    x=rnd.random()
    plan[(c[0],c[1])]="meeting_booked" if x<0.02 else "replied" if x<0.10 else "bounced" if x<0.14 else None
# keep the demo meaningful: goal 1 gets at least 2 simulated meetings, 1 reply, 1 bounce
for need,n in (("meeting_booked",2),("replied",1),("bounced",1)):
    have=sum(1 for v in plan.values() if v==need)
    for c in cands:
        if have>=n: break
        if plan[(c[0],c[1])] is None: plan[(c[0],c[1])]=need; have+=1
cnt=0
for c in cands:
    t=plan[(c[0],c[1])]
    if t:
        if t=="meeting_booked": ev(c,"replied"); cnt+=1
        ev(c,t); cnt+=1
print("posted",cnt,"simulated events")
