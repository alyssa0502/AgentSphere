# -*- coding: utf-8 -*-
"""探测 create 时挂 EVS 的 metadata 保留键名：用无盘旧快照建沙箱，逐个候选键注入 agentStorageMounts JSON，看 /mnt 是否挂上。"""
import json, os, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.environ["E2B_API_URL"] = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
os.environ["E2B_SANDBOX_URL"] = "https://agent-gateway-xzh-haztsztbmi.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
from e2b import Sandbox
REF = "50f792a8-08ae-404f-b287-1b3b126c258d:ef1f11b8-4e25-4c3d-9bc7-fd403aa1f58a"  # 无盘旧快照
REUSE = "probe-evs"
CFG_JSON = json.dumps({"agentStorageMounts": [{"storageTemplateName": "10datastorge", "mountDir": "/mnt",
                                                 "readOnly": False, "reuseKey": REUSE}]})
CANDS = [
    "agentsandbox.storage.agent",
    "agentsandbox.storage.agentStorage",
    "agentsandbox.storage.agentstorage",
    "agentsandbox.storage.agent_storage",
    "agentsandbox.storage.agent-storage",
    "agentsandbox.storage.agentStorageMounts",
    "agentsandbox.storage.agents",
    "agentsandbox.storage.evs",
    "agentsandbox.storage.disk",
    "agentsandbox.storage.agentvolume",
    "agentsandbox.storage.volume",
    "agentsandbox.storage.agentVolume",
    "agentsandbox.storage.dataDisk",
]
for cand in CANDS:
    sb = None
    try:
        md = {REUSE: "v1", cand: CFG_JSON}
        sb = Sandbox.create(template=REF, timeout=120, metadata=md)
        r = sb.commands.run("lsblk -nr -o NAME,SIZE,MOUNTPOINT | grep -E 'vdc|/mnt' || echo NO_DISK", user="root", cwd="/root", timeout=15)
        out = r.stdout.strip().replace("\n", " | ")
        hit = "vdc" in out
        print(f"{'HIT ' if hit else 'miss'} {cand:48s} -> {out}", flush=True)
        if hit:
            r2 = sb.commands.run("df -hT /mnt", user="root", cwd="/root", timeout=15)
            print(r2.stdout.strip())
            break
    except Exception as e:
        print(f"ERR  {cand:48s} -> {type(e).__name__}: {str(e)[:200]}", flush=True)
    finally:
        if sb is not None:
            try: sb.kill()
            except Exception: pass
