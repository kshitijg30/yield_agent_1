#!/usr/bin/env bash
set -uo pipefail
umask 077
Y="$(cd "$(dirname "$0")/.." && pwd)"; cd "$Y"
URL="${YIELD_URL:-http://127.0.0.1:8840}"
bash agents/setup_keys.sh
python3 agents/create_goals.py
python3 agents/run_agent.py sdr-cnc & P1=$!
python3 agents/run_agent.py buyer-research & P2=$!
python3 agents/run_agent.py market-mapper & P3=$!
wait $P1 $P2 $P3
# handoff: sdr-cnc's best query (most results) via the ledger API
PQ=$(python3 - "$URL" "$Y/var/access_code.txt" <<'PY'
import sys,json,urllib.request,urllib.parse
url,codef=sys.argv[1:3]
code=open(codef).read().strip()
# login to get the cookie
req=urllib.request.Request(url+"/login",data=urllib.parse.urlencode({"code":code}).encode())
class NoRedir(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*a,**k): return None
op=urllib.request.build_opener(NoRedir)
try: r=op.open(req)
except urllib.error.HTTPError as e: r=e
ck=r.headers.get("Set-Cookie","").split(";")[0]
q=urllib.request.Request(url+"/api/queries?agent=sdr-cnc&limit=50",headers={"Cookie":ck})
rows=json.load(urllib.request.urlopen(q))
rows=rows.get("queries",rows) if isinstance(rows,dict) else rows
rows=[x for x in rows if x.get("result_count",0)>0 and "company" in x.get("endpoint","")]
rows.sort(key=lambda x:(-x["result_count"],x["created_at"]))
print(rows[0]["query_id"] if rows else "")
PY
)
echo "handoff parent query: ${PQ:-none}"
python3 agents/run_agent.py handoff-closer "PARENT_QUERY_ID=${PQ}"
