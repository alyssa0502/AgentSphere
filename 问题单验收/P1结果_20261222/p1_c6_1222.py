# -*- coding: utf-8 -*-
"""P1-C6 补充： paused 状态直接 kill，随后同 key 重建（保留策略）与数据校验。"""
import json, os, sys, time
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.environ["E2B_API_URL"] = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
os.environ["E2B_SANDBOX_URL"] = "https://agent-gateway-xzh-haztsztbmi.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
from e2b import Sandbox
REF = "50f792a8-08ae-404f-b287-1b3b126c258d:6b1325e6-0a35-41c1-bd1e-d5fb43c3d48d"
MK = "issues-single-1221"; TAG = time.strftime("%m%d%H%M%S"); key = f"p0-c6p-{TAG}"
rec = {"key": key}; sb = sb2 = None
try:
    sb = Sandbox.create(template=REF, timeout=300, metadata={MK: key})
    sb.commands.run(f"echo paused-kill-{TAG} > /mnt/c6.txt && sync", user="root", cwd="/root", timeout=20)
    sb.pause()
    t0 = time.time()
    try:
        sb.kill(); rec["kill_while_paused"] = "OK"
    except Exception as e:
        rec["kill_while_paused"] = f"ERR {type(e).__name__}: {str(e)[:200]}"
    sb = None
    # wait recreate retry
    errs = []; wait = None
    t1 = time.time()
    while time.time() - t1 < 30:
        try:
            sb2 = Sandbox.create(template=REF, timeout=300, metadata={MK: key}); wait = round(time.time() - t1, 2); break
        except Exception as e:
            errs.append(str(e)[:160]); time.sleep(1)
    rec["recreate_wait_s"] = wait; rec["errs"] = len(errs); rec["err_sample"] = errs[:2]
    if sb2 is not None:
        rec["marker_after"] = sb2.commands.run("cat /mnt/c6.txt 2>/dev/null || echo MISSING", user="root", cwd="/root", timeout=20).stdout.strip()
finally:
    for x in (sb, sb2):
        if x is not None:
            try: x.kill()
            except Exception: pass
p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "p1_c6_results_1222.json")
with open(p, "w", encoding="utf-8") as f: json.dump(rec, f, ensure_ascii=False, indent=2)
print(json.dumps(rec, ensure_ascii=False))
