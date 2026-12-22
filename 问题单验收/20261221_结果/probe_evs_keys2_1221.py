# -*- coding: utf-8 -*-
"""扩大探测 create 时 EVS 挂载的 metadata 保留键名（值统一为 {"agentStorageMounts":[...]} JSON）。"""
import json, os, sys, urllib.request
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.environ["E2B_API_URL"] = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
os.environ["E2B_SANDBOX_URL"] = "https://agent-gateway-xzh-haztsztbmi.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
from e2b import Sandbox
REF = "50f792a8-08ae-404f-b287-1b3b126c258d:ef1f11b8-4e25-4c3d-9bc7-fd403aa1f58a"
REUSE = "probe-evs"
ITEM = {"storageTemplateName": "10datastorge", "mountDir": "/mnt", "readOnly": False, "reuseKey": REUSE}
CFG_JSON = json.dumps({"agentStorageMounts": [ITEM]}, separators=(",", ":"))
CANDS = [
    "agentsandbox.storage.agentStorageTemplate", "agentsandbox.storage.agentStorageTemplates",
    "agentsandbox.storage.storageTemplate", "agentsandbox.storage.storageTemplates",
    "agentsandbox.storage.volumeMounts", "agentsandbox.storage.agentVolumeMounts",
    "agentsandbox.storage.agent-volumes", "agentsandbox.storage.dataVolumes",
    "agentsandbox.storage.agentData", "agentsandbox.storage.agentDisk",
    "agentsandbox.storage.evsVolume", "agentsandbox.storage.evsVolumes",
    "agentsandbox.storage.block", "agentsandbox.storage.blockDevices",
    "agentsandbox.storage.mounts", "agentsandbox.storage.template",
    "agentsandbox.storage.agentMounts", "agentsandbox.storage.agentStorageMount",
    "agentsandbox.storage.agent-storage-mounts", "agentsandbox.agentstorage",
    "agentsandbox.agentStorageMounts", "agentsandbox.storage.reuse",
    "agentsandbox.storage.storageTemplateName", "agentsandbox.storage.agentstorage-mounts",
    "agentsandbox.storage.agentStorage-mounts", "agentsandbox.storage.agent_storage_mounts",
]
BASE = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
def get_sb(sid):
    req = urllib.request.Request(f"{BASE}/sandboxes/{sid}", headers={"X-Api-Key": os.environ["E2B_API_KEY"]})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read())
    except Exception:
        return {}
for cand in CANDS:
    sb = None
    try:
        sb = Sandbox.create(template=REF, timeout=90, metadata={REUSE: "v1", cand: CFG_JSON})
        r = sb.commands.run("lsblk -nr -o NAME,SIZE,MOUNTPOINT | grep -E 'vdc|/mnt' || echo NO_DISK", user="root", cwd="/root", timeout=15)
        out = r.stdout.strip().replace("\n", " | ")
        hit = "vdc" in out
        g = get_sb(sb.sandbox_id)
        mdkeys = list((g.get("metadata") or {}).keys())
        consumed = cand not in mdkeys
        print(f"{'HIT ' if hit else 'miss'} {cand:52s} -> {out}  consumed={consumed}", flush=True)
        if hit:
            print("  storageConfig:", json.dumps(g.get("storageConfig"), ensure_ascii=False))
            break
    except Exception as e:
        print(f"ERR  {cand:52s} -> {type(e).__name__}: {str(e)[:180]}", flush=True)
    finally:
        if sb is not None:
            try: sb.kill()
            except Exception: pass
