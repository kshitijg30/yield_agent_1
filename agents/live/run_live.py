#!/usr/bin/env python3
"""Run one real claude -p sales-research agent against Payoff over MCP; stream JSONL events for a UI to tail.
usage: run_live.py --task "..." [--agent-key yk_...] [--out var/live/<run_id>.jsonl] [--max-credits 60]"""
import argparse, json, os, subprocess, sys, tempfile, time, uuid
from pathlib import Path
Y = Path(__file__).resolve().parents[2]
STRIP = ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY"]
TOOLS = ["payoff_start_job", "payoff_advise", "payoff_my_performance", "payoff_report_outcome", "payoff_search_companies", "payoff_search_people", "payoff_find_emails", "payoff_checkpoint", "payoff_job_status"]
SYSTEM = """You are a sales-research agent working through the Payoff gateway (recorded sample data; searches are cheap). Tools: payoff_* only.
1. FIRST call payoff_start_job once with the user's task. It returns a job_id and the checkpoints Payoff will judge.
2. THEN call payoff_advise (job_id, planned = your intended first search) BEFORE searching. Follow its `do` advice for countries/industries (but keep to what the task asks). If it says explore=true, deliberately try a different country, industry or pattern than advised. If advice is unavailable or empty, just proceed sensibly. Say in one sentence what you will do because of it.
3. Search within a budget of at most {budget} credits (each result shows credits_est; email lookups cost 1 credit per profile): payoff_search_companies (query + countries), then payoff_search_people (from_query_id of the company search, titles like owner/founder/CEO/managing director), then payoff_find_emails (from_query_id of the people search; only a few profiles). Give every search a plain-English `step`. If a search returns nothing, broaden it once, then move on.
4. For each checkpoint the results support, call payoff_checkpoint with job_id, the checkpoint name, a lead_id from the results, and `evidence` = ONE exact value copied from that lead's row (its email address, its person name, or its company name; never a list or paraphrase). Only report checkpoints the results actually show.
5. Never claim replies, meetings, pilots or anything that happens outside Payoff's search results; never call payoff_report_outcome (you have no outside system); never send email. Those are recorded later by outside systems.
6. Finish with payoff_job_status and payoff_my_performance, then ONE plain line on how you did (credits spent, checkpoints reached, and that outcomes are still maturing if so) plus a 2-line summary. At most 16 tool calls."""


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z"


def short(v, n=160):
    s = v if isinstance(v, str) else json.dumps(v, separators=(",", ":"))
    return s if len(s) <= n else s[:n - 1] + "…"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", required=True)
    ap.add_argument("--agent-key")
    ap.add_argument("--out")
    ap.add_argument("--max-credits", type=int, default=60)
    ap.add_argument("--timeout", type=int, default=360)
    ap.add_argument("--max-turns", type=int, default=25)
    a = ap.parse_args()
    run_id = "live_" + time.strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex[:4]
    out = Path(a.out) if a.out else Y / "var" / "live" / (run_id + ".jsonl")
    if not out.is_absolute():
        out = Y / out
    out.parent.mkdir(parents=True, exist_ok=True)
    os.umask(0o077)
    f = open(out, "a", buffering=1)

    def emit(kind, text, data=None):
        f.write(json.dumps({"ts": now(), "kind": kind, "text": text, "data": data or {}}) + "\n"); f.flush()

    key = a.agent_key or os.environ.get("PAYOFF_AGENT_KEY") or json.load(open(Y / "var" / "live-demo-agent.key.json"))["key"]
    url = os.environ.get("PAYOFF_URL") or os.environ.get("YIELD_URL") or "http://127.0.0.1:8840"
    cfg = Path(tempfile.mkdtemp(prefix="payoff-live-")) / "mcp.json"
    cfg.write_text(json.dumps({"mcpServers": {"payoff": {"command": "python3", "args": [str(Y / "mcp" / "payoff_mcp.py")],
                                                        "env": {"PAYOFF_URL": url, "PAYOFF_KEY": key}}}}))
    os.chmod(cfg, 0o600)
    env = {k: v for k, v in os.environ.items() if k not in STRIP}
    cmd = ["claude", "-p", "Task: " + a.task, "--model", "sonnet", "--strict-mcp-config", "--mcp-config", str(cfg),
           "--allowedTools"] + ["mcp__payoff__" + t for t in TOOLS] + [
           "--tools", "", "--permission-mode", "dontAsk", "--setting-sources", "", "--disable-slash-commands", "--no-session-persistence",
           "--max-turns", str(a.max_turns), "--output-format", "stream-json", "--verbose",
           "--append-system-prompt", SYSTEM.format(budget=a.max_credits)]
    emit("message", "Agent starting", {"run_id": run_id, "task": a.task})
    calls, ok = {}, False
    t0 = time.time()
    try:
        p = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(Y))
        import threading
        killer = threading.Timer(a.timeout, p.kill); killer.start()
        for line in p.stdout:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            t = m.get("type")
            if t == "assistant":
                for b in (m.get("message") or {}).get("content") or []:
                    if b.get("type") == "text" and b["text"].strip():
                        emit("message", short(b["text"].strip(), 400))
                    elif b.get("type") == "tool_use":
                        n = b["name"].replace("mcp__payoff__", "")
                        calls[b["id"]] = (n, b.get("input") or {})
                        emit("tool_call", ("Asking Payoff for advice" if n == "payoff_advise" else "Calling %s: %s" % (n, short(b.get("input") or {}, 140))), {"tool": n, "input": b.get("input")})
            elif t == "user":
                for b in (m.get("message") or {}).get("content") or []:
                    if not isinstance(b, dict) or b.get("type") != "tool_result":
                        continue
                    n, inp = calls.get(b.get("tool_use_id"), ("?", {}))
                    c = b.get("content")
                    txt = "".join(x.get("text", "") for x in c) if isinstance(c, list) else str(c)
                    try:
                        r = json.loads(txt)
                    except ValueError:
                        r = {"raw": txt[:300]}
                    err = bool(b.get("is_error"))
                    if n == "payoff_start_job" and not err:
                        emit("job", "Job %s opened with %d checkpoints: %s" % (r.get("job_id"), len(r.get("checkpoints", [])), ", ".join(c["name"] for c in r.get("checkpoints", []))),
                             {"job_id": r.get("job_id"), "title": r.get("title"), "checkpoints": r.get("checkpoints")})
                    elif n == "payoff_advise":
                        emit("tool_result", "Asked Payoff for advice \u2192 told: " + str(r.get("headline")),
                             {"tool": n, "confidence": r.get("confidence"), "explore": r.get("explore"), "do": r.get("do"), "avoid": r.get("avoid"),
                              "expected_credits_per_success": r.get("expected_credits_per_success"), "planned_check": r.get("planned_check"), "error": err})
                    elif n == "payoff_my_performance":
                        _c = r.get("credits", (r.get("job") or {}).get("credits")); _cps = r.get("credits_per_success_matured")
                        emit("tool_result", "Spent %s credits. %s%s" % (round(float(_c or 0), 1), ("%s credits per success so far. " % round(float(_cps), 1)) if _cps not in (None, "None") else "No matured successes yet. ", "; ".join(r.get("suggestions") or []) or r.get("maturing_note", "")),
                             {"tool": n, "performance": r, "error": err})
                    elif n == "payoff_job_status":
                        _s = r.get("success") or {}
                        emit("tool_result", "Spent %s credits. %s" % (round(float(r.get("credits") or 0), 1), ("Successes: %s of %s target." % (_s.get("reached", 0), _s.get("target"))) if isinstance(_s, dict) and _s.get("target") else ("Successes: %s." % (_s.get("reached", 0) if isinstance(_s, dict) else _s))), {"tool": n, "status": r, "error": err})
                    elif n == "payoff_checkpoint":
                        emit("checkpoint", "Checkpoint '%s': %s" % (inp.get("checkpoint"), ("trust " + str(r.get("trust")) + (", counted" if r.get("counted") else ", not counted")) if not err else "refused (%s)" % r.get("error")),
                             {"checkpoint": inp.get("checkpoint"), "evidence": inp.get("evidence"), "result": r, "error": err})
                    else:
                        cnt = r.get("count")
                        emit("tool_result", ("%s returned %s rows (est. %s credits)" % (n, cnt, r.get("credits_est"))) if cnt is not None and not err else "%s: %s" % (n, short(r, 160)),
                             {"tool": n, "query_id": r.get("query_id"), "count": cnt, "credits_est": r.get("credits_est"), "error": err})
            elif t == "result":
                ok = not m.get("is_error")
                emit("done" if ok else "error", short(m.get("result") or m.get("subtype") or "", 4000),
                     {"run_id": run_id, "turns": m.get("num_turns"), "seconds": round(time.time() - t0, 1), "subtype": m.get("subtype")})
        p.wait(); killer.cancel()
        if p.returncode not in (0, None) and not ok:
            emit("error", "claude exited %s: %s" % (p.returncode, short(p.stderr.read(), 300)))
    except Exception as e:
        emit("error", "runner failed: %s: %s" % (type(e).__name__, e))
    finally:
        try:
            cfg.unlink(); cfg.parent.rmdir()
        except OSError:
            pass
    print(run_id, out)
    return 0 if ok else 1


sys.exit(main())
