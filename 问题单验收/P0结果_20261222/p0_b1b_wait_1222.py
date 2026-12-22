# -*- coding: utf-8 -*-
"""P0 补充：B1 保留复用（等待盘 available 后重试）+ 释放延迟测量；B5 等待后复用数据。"""
import json, os, sys, time
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.environ["E2B_API_URL"] = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
os.environ["E2B_SANDBOX_URL"] = "https://agent-gateway-xzh-haztsztbmi.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
from e2b import Sandbox
BASE = os.environ["E2B_API_URL"]
import urllib.request
KEY = os.environ["E2B_API_KEY"]
NEW_REF = "50f792a8-08ae-404f-b287-1b3b126c258d:6b1325e6-0a35-41c1-bd1e-d5fb43c3d48d"
META_KEY = "issues-single-1221"
TAG = time.strftime("%m%d%H%M%S")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "p0_wait_results_1222.json")


def sb_info(sid):
    req = urllib.request.Request(f"{BASE}/sandboxes/{sid}", headers={"X-Api-Key": KEY})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            g = json.loads(resp.read())
        return g.get("storageConfig"), g.get("state"), g.get("metadata")
    except Exception as e:
        return str(e), None, None


def run(sb, cmd):
    try:
        return sb.commands.run(cmd, user="root", cwd="/root", timeout=20).stdout.strip()
    except Exception as e:
        return f"<ERR {e}>"


def wait_recreate(key, max_wait=180, interval=1.0):
    """kill 后反复尝试 create 直到成功；返回 (elapsed, sb, err_list)。"""
    t0 = time.time(); errs = []
    while time.time() - t0 < max_wait:
        try:
            sb = Sandbox.create(template=NEW_REF, timeout=300, metadata={META_KEY: key})
            return round(time.time() - t0, 2), sb, errs
        except Exception as e:
            errs.append(str(e)[:120])
            time.sleep(interval)
    return None, None, errs


res = {}
# B1: write marker, kill, poll recreate, check data retained
key = f"p0-b1b-{TAG}"
sb = None; sb2 = None
try:
    sb = Sandbox.create(template=NEW_REF, timeout=300, metadata={META_KEY: key})
    sc, st, md = sb_info(sb.sandbox_id)
    content = f"b1b-marker-{TAG}"
    run(sb, f"echo {content} > /mnt/marker.txt && sync")
    sha = run(sb, "sha256sum /mnt/marker.txt")
    sb.kill(); sb = None
    wait, sb2, errs = wait_recreate(key)
    rec = {"key": key, "first_sc": sc, "sha_before": sha, "recreate_wait_s": wait,
           "errors_before_ready": len(errs), "first_errors": errs[:3]}
    if sb2 is not None:
        sc2, st2, md2 = sb_info(sb2.sandbox_id)
        rec.update({"second_sc": sc2, "marker_after": run(sb2, "cat /mnt/marker.txt 2>/dev/null || echo MISSING"),
                    "sha_after": run(sb2, "sha256sum /mnt/marker.txt 2>/dev/null || echo MISSING")})
        sb2.kill(); sb2 = None
    res["B1"] = rec
    print("B1:", json.dumps(rec, ensure_ascii=False)[:900], flush=True)
finally:
    if sb is not None:
        try: sb.kill()
        except Exception: pass
    if sb2 is not None:
        try: sb2.kill()
        except Exception: pass

# B5 释放延迟: 3 个 key, create -> kill -> poll until available -> kill
lat = []
for i in range(3):
    k = f"p0-rel-{TAG}-{i}"
    s = None; s2 = None
    try:
        s = Sandbox.create(template=NEW_REF, timeout=300, metadata={META_KEY: k})
        sc, st, md = sb_info(s.sandbox_id)
        s.kill(); s = None
        wait, s2, errs = wait_recreate(k, max_wait=180)
        rec = {"i": i, "wait_s": wait, "errs": len(errs), "err_sample": errs[:2]}
        if s2 is not None:
            sc2, st2, md2 = sb_info(s2.sandbox_id)
            rec["same_id"] = (sc and sc2 and sc["agentStorageMounts"][0]["agentStorageID"] == sc2["agentStorageMounts"][0]["agentStorageID"])
            s2.kill(); s2 = None
        lat.append(rec)
        print("REL:", json.dumps(rec, ensure_ascii=False), flush=True)
    finally:
        if s is not None:
            try: s.kill()
            except Exception: pass
        if s2 is not None:
            try: s2.kill()
            except Exception: pass
res["release_latency"] = lat
with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, ensure_ascii=False, indent=2)
print("SAVED", OUT)
