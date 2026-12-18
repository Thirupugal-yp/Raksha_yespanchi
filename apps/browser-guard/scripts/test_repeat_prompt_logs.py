"""Same prompt sent twice must create two Prompt Log posts, not skip the second Send."""
import os
import sys
import tempfile
import time

sys.path.insert(0, "agent")
sys.path.insert(0, "proxy/gateway_proxy_parts")
import guard_platform

TMP = tempfile.mkdtemp()
guard_platform.data_dir = lambda *a, **k: TMP

import config_caches_rules as ccr

failed = 0


def check(name, cond, detail=""):
    global failed
    print(("PASS" if cond else "FAIL"), name, detail)
    failed += not cond


posts = []
ccr.send_to_backend = lambda *a, **k: posts.append(a[2] if len(a) > 2 else k.get("prompt"))
ccr.is_monitored_ai_site = lambda d: (True, d, d)
ccr.is_already_handled_by_extension = lambda *a, **k: False
ccr._prompt_log_wait_seconds = lambda d: 0.0

ccr.begin_prompt_send()
ccr.log_prompt_async("NewAI", "brand-new-target.ai", "same prompt twice", "127.0.0.1", "https://brand-new-target.ai/chat", "POST")
time.sleep(0.15)
check("first send logs", posts == ["same prompt twice"], str(posts))

ccr.log_repeat_prompt_if_new_send(
    "NewAI", "brand-new-target.ai", "same prompt twice", "127.0.0.1", "https://brand-new-target.ai/chat", "POST",
)
time.sleep(0.15)
check("packet retry within 500ms stays one row", posts == ["same prompt twice"], str(posts))

time.sleep(0.55)
ccr.log_repeat_prompt_if_new_send(
    "NewAI", "brand-new-target.ai", "same prompt twice", "127.0.0.1", "https://brand-new-target.ai/chat", "POST",
)
time.sleep(0.15)
check("same prompt sent again logs a second row", posts == ["same prompt twice", "same prompt twice"], str(posts))

rec = {"time": time.time() - 2, "host": "brand-new-target.ai", "eval_id": "old", "preview": "same prompt twice", "logged": True, "phase": "send"}
check("old logged eval is claimable once", ccr._text_eval_claim_ok(rec) is True)
ccr._TEXT_EVAL_CLAIMS[(round(float(rec["time"]), 3), "brand-new-target.ai", "old")] = time.monotonic() - 1.2
check("same logged eval is not reused for a later identical Send", ccr._text_eval_claim_ok(rec) is False)

print("ALL OK" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
