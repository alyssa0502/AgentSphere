# -*- coding: utf-8 -*-
"""再探：对最可能的 key 尝试不同 value 形态，以及新增候选键。"""
import json, os, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.environ["E2B_API_URL"] = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
os.environ["E2B_SANDBOX_URL"] = "https://agent-gateway-xzh-haztsztbmi.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
from e2b import Sandbox
REF = "50f792a8-08ae-404f-b287-1b3b126c258d:ef1f11b8-4e25-4c3d-9bc7-fd403aa1f58a"
REUSE = "probe-evs"
ITEM = {"storageTemplateName": "10datastorge", "mountDir": "/mnt", "readOnly": False, "reuseKey": REUSE}
mj = lambda o: json.dumps(o, separators=(",", ":"))
tests = []
for k in ["agentsandbox.storage.agent", "agentsandbox.storage.agentStorage", "agentsandbox.storage.agentstorage"]:
    for tag, val in [("arr", mj([ITEM])), ("mounts", mj({"mounts": [ITEM]})),
                     ("single", mj({"agentStorageMounts": ITEM})), ("obj", mj(ITEM)),
                     ("name", "10datastorge")]:
        tests.append((k, tag, val))
for k in ["agentsandbox.storage.agentstoragemounts", "agentsandbox.storage.agentStorageTemplateName",
          "agentsandbox.storage.agent-storage-templates", "agentsandbox.storage.agent_storage_template",
          "agentsandbox.storage.agentdataDisk", "agentsandbox.storage.diskTemplate",
          "agentsandbox.storage.agent-storage", "agentsandbox.storage.datastorage",
          "agentsandbox.storage.agentstorage.template", "agentsandbox.storage.volume-template"]:
    tests.append((k, "mounts", mj({"agentStorageMounts": [ITEM]})))
for k, tag, val in tests:
    sb = None
    try:
        sb = Sandbox.create(template=REF, timeout=60, metadata={REUSE: "v1", k: val})
        r = sb.commands.run("lsblk -nr -o NAME,SIZE,MOUNTPOINT | grep -E 'vdc|/mnt' || echo NO_DISK", user="root", cwd="/root", timeout=15)
        out = r.stdout.strip().replace("\n", " | ")
        hit = "vdc" in out
        print(f"{'HIT ' if hit else 'miss'} {k:48s} [{tag:7s}] -> {out}", flush=True)
        if hit:
            print("  !! FOUND", k, tag, val)
            break
    except Exception as e:
        print(f"ERR  {k:48s} [{tag:7s}] -> {type(e).__name__}: {str(e)[:160]}", flush=True)
    finally:
        if sb is not None:
            try: sb.kill()
            except Exception: pass
