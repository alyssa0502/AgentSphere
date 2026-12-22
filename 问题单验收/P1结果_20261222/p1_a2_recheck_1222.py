# -*- coding: utf-8 -*-
"""A2 复测：对每个被 StartTemplateBuild 接受的 mountDir 用合法 reuse_key 创建沙箱，检查实际挂载点/行为。"""
import json, os, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.environ["E2B_API_URL"] = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
os.environ["E2B_SANDBOX_URL"] = "https://agent-gateway-xzh-haztsztbmi.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
from e2b import Sandbox
import urllib.request
BASE = os.environ["E2B_API_URL"]; KEY = os.environ["E2B_API_KEY"]
TID = "11e6ef7a-ad44-40e1-b008-a7699c292aaf"
CASES = [
    ("invalid_root", "/root/x", "7976998c-6fe2-4a75-98c5-bd7526c8baff"),
    ("invalid_etc", "/etc/x", "63c2e97c-58e1-4032-b3cb-a8de92bc166a"),
    ("outside_allowed", "/aio/x", "c5a758e9-31fc-4226-b844-d1f832621953"),
    ("empty", "", "72ad7829-b1a7-4302-81d3-70280fce4716"),
    ("tmp_legal", "/tmp/p1dir", "3844d30d-b4b6-40ac-855d-02c9a726da6a"),
    ("data_legal", "/data", "59ca9ff8-fa71-459e-a680-81402fa3c0aa"),
]
def info(sid):
    req = urllib.request.Request(f"{BASE}/sandboxes/{sid}", headers={"X-Api-Key": KEY})
    try:
        with urllib.request.urlopen(req, timeout=20) as r: return json.loads(r.read())
    except Exception as e: return {"err": str(e)}
def run(sb, cmd):
    try: return sb.commands.run(cmd, user="root", cwd="/root", timeout=20).stdout.strip()
    except Exception as e: return f"<ERR {type(e).__name__}: {str(e)[:200]}>"
out = []
for i, (tag, md, bid) in enumerate(CASES):
    rec = {"tag": tag, "configured_mountDir": md, "buildID": bid}
    sb = None
    try:
        sb = Sandbox.create(template=f"{TID}:{bid}", timeout=180, metadata={"p1mnt": f"p1a2-{i}-1222"})
        rec["ok"] = True
        g = info(sb.sandbox_id)
        rec["storageConfig"] = g.get("storageConfig")
        rec["lsblk"] = run(sb, "lsblk -nr -o NAME,SIZE,MOUNTPOINT | grep vdc || echo NO_VDC")
        rec["mounts"] = run(sb, "findmnt -n -o TARGET,SOURCE,FSTYPE | grep -E 'vdc|autofs|/mnt|/workspace|/data|/tmp/p1dir|/aio|/root/x|/etc/x' || echo NONE")
        rec["target_ls"] = run(sb, f"ls -ld {md if md else '/workspace'} 2>&1; df -hT {md if md else '/workspace'} 2>&1 | tail -1")
        rec["root_home"] = run(sb, "ls -la /root | head -8; echo ---; ls -la /etc/x 2>/dev/null | head -5")
        rec["write_test"] = run(sb, f"touch {md if md else '/workspace'}/p1write 2>&1 && echo write-ok || echo write-fail")
    except Exception as e:
        rec["ok"] = False; rec["error"] = f"{type(e).__name__}: {str(e)[:400]}"
    finally:
        if sb is not None:
            try: sb.kill()
            except Exception: pass
    out.append(rec)
    print(json.dumps(rec, ensure_ascii=False)[:1200], flush=True)
p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "p1_a2_recheck_1222.json")
with open(p, "w", encoding="utf-8") as f: json.dump(out, f, ensure_ascii=False, indent=2)
print("SAVED", p)
