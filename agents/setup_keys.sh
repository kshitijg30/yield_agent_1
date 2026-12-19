#!/usr/bin/env bash
# Issue a Yield key per agent (once) and write agents/conf/<id>.mcp.json (0600).
set -euo pipefail
umask 077
Y="$(cd "$(dirname "$0")/.." && pwd)"
URL="${YIELD_URL:-http://127.0.0.1:8840}"
for id in sdr-cnc buyer-research market-mapper handoff-closer; do
  conf="$Y/agents/conf/$id.mcp.json"
  [ -s "$conf" ] && continue
  name=$(python3 -c "import json,sys;print(json.load(open('$Y/agents/agents.json'))['$id']['name'])")
  purpose=$(python3 -c "import json,sys;print(json.load(open('$Y/agents/agents.json'))['$id']['purpose'])")
  key=$(python3 "$Y/server.py" --issue-key "$id" --cap 150 --name "$name" --purpose "$purpose" | grep -o 'yk_[A-Za-z0-9_-]*' | head -1)
  [ -n "$key" ] || { echo "no key for $id" >&2; exit 1; }
  python3 - "$conf" "$Y" "$URL" "$key" <<'PY'
import json,sys
conf,y,url,key=sys.argv[1:5]
json.dump({"mcpServers":{"yield":{"command":"python3","args":[y+"/mcp_yield.py"],"env":{"YIELD_URL":url,"YIELD_KEY":key}}}},open(conf,"w"),indent=1)
PY
  chmod 600 "$conf"; echo "issued $id"
done
