# -*- coding: utf-8 -*-
"""验证多快照模板 issues-accept-1221 新 EVS 快照：create 1 台并检查 /mnt 挂载。"""
import os, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.environ["E2B_API_URL"] = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
os.environ["E2B_SANDBOX_URL"] = "https://agent-gateway-xzh-haztsztbmi.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
from e2b import Sandbox
REF = "bb04c4bd-bd2b-4ca5-9c9e-d025fd06e5f9:98e896b1-ae7b-4d08-8b99-84d60dea656a"
sb = None
try:
    sb = Sandbox.create(template=REF, timeout=300, metadata={"issues-accept-1221": "evs-verify"})
    print("sid", sb.sandbox_id)
    for cmd in ["df -hT /mnt", "lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT",
                "grep -E ' /mnt ' /proc/self/mountinfo | head -3",
                "touch /mnt/.evs_probe && echo write-ok && rm -f /mnt/.evs_probe"]:
        r = sb.commands.run(cmd, user="root", cwd="/root", timeout=20)
        print(f"$ {cmd}\n  exit={r.exit_code}\n{r.stdout.strip()}")
finally:
    if sb is not None:
        try: sb.kill(); print("[kill] done")
        except Exception as e: print("[kill] err", repr(e))
