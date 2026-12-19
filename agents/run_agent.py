#!/usr/bin/env python3
"""Run one fleet agent with claude -p. usage: run_agent.py <agent_id> [extra task text]"""
import json, os, subprocess, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent
YIELD = ROOT.parent
STRIP = ["ANTHROPIC_API_KEY","ANTHROPIC_AUTH_TOKEN","ANTHROPIC_BASE_URL","CLAUDE_CODE_USE_BEDROCK","CLAUDE_CODE_USE_VERTEX","CLAUDE_CODE_USE_FOUNDRY"]

def main():
    aid = sys.argv[1]; extra = " ".join(sys.argv[2:])
    conf = ROOT/"conf"/f"{aid}.mcp.json"
    if not conf.exists(): sys.exit(f"missing {conf}; run setup_keys.sh")
    system = (ROOT/"prompts"/"common.md").read_text() + "\n" + (ROOT/"prompts"/f"{aid}.md").read_text()
    task = f"Begin your task now. {extra}".strip()
    env = {k:v for k,v in os.environ.items() if k not in STRIP}
    ts = time.strftime("%Y%m%dT%H%M%S")
    log = ROOT/"logs"/f"{aid}-{ts}.jsonl"
    cmd = ["claude","-p",task,"--model","sonnet","--mcp-config",str(conf),"--strict-mcp-config",
           "--allowedTools","mcp__yield__*","--permission-mode","dontAsk","--setting-sources","",
           "--disable-slash-commands","--no-session-persistence","--output-format","stream-json","--verbose",
           "--tools","","--append-system-prompt",system]
    try:
        with open(log,"w") as f:
            p = subprocess.run(cmd, env=env, stdout=f, stderr=subprocess.STDOUT, timeout=600, cwd=str(ROOT))
        rc = p.returncode
    except subprocess.TimeoutExpired:
        rc = 124
    print(f"{aid}: exit {rc} log {log}")
    return rc
sys.exit(main())
