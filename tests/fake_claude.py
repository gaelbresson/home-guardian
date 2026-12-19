#!/usr/bin/env python3
"""Faux « claude » : reproduit la sortie stream-json de Claude Code (essais sans abonnement)."""
import json, os, sys, uuid
args = sys.argv[1:]
prompt = sys.stdin.read()
log = os.environ.get("FAKE_CLAUDE_LOG")
if log:
    with open(log, "a") as f:
        f.write(json.dumps({"args": args, "prompt": prompt, "token": os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")}) + "\n")
state = os.environ.get("FAKE_CLAUDE_STATE")
util = 10.0
if state and os.path.exists(state):
    util = float(open(state).read())
step = float(os.environ.get("FAKE_CLAUDE_STEP", "2.5"))
util += step
if state:
    open(state, "w").write(str(util))
sid = args[args.index("--resume") + 1] if "--resume" in args else str(uuid.uuid4())
out = lambda m: print(json.dumps(m), flush=True)
out({"type": "system", "subtype": "init", "session_id": sid, "tools": [], "model": "claude-sonnet-5-5"})
if "--allowedTools" in args:
    out({"type": "assistant", "session_id": sid, "message": {"content": [{"type": "tool_use", "name": "mcp__hg__get_overview", "input": {}}]}})
if os.environ.get("FAKE_CLAUDE_NO_RATE") != "1":
    frac = os.environ.get("FAKE_CLAUDE_FRACTION") == "1"
    out({"type": "rate_limit_event", "session_id": sid, "rate_limit_info": {"status": "allowed", "rateLimitType": "five_hour",
         "utilization": util / 100 if frac else util, "resetsAt": (int(__import__("time").time()) // 3600 + 3) * 3600}})
out({"type": "result", "subtype": "success", "is_error": False, "session_id": sid, "result": "Tout va bien à la maison : " + prompt[:30],
     "total_cost_usd": float(os.environ.get("FAKE_CLAUDE_COST", "0.04")), "usage": {"input_tokens": 1200, "output_tokens": 80}})
