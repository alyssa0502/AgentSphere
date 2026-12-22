# -*- coding: utf-8 -*-
"""验证 issues-single-1221 新快照（带 10G EVS 盘）：create 沙箱并检查 /mnt 挂载。"""
import os, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.environ["E2B_API_URL"] = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
os.environ["E2B_SANDBOX_URL"] = "https://agent-gateway-xzh-haztsztbmi.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
from e2b import Sandbox
REF = "50f792a8-08ae-404f-b287-1b3b126c258d:6b1325e6-0a35-41c1-bd1e-d5fb43c3d48d"
sb = None
try:
    sb = Sandbox.create(template=REF, timeout=300, metadata={"issues-single-1221": "test1"})
    print("sid", sb.sandbox_id)
    for cmd in ["df -hT /mnt", "lsblk -o NAME,SIZE,TYPE,MOUNTPOINT 2>/dev/null || true",
                "grep -E ' /mnt ' /proc/self/mountinfo | head -3",
                "touch /mnt/.evs_probe && echo write-ok && rm -f /mnt/.evs_probe"]:
        r = sb.commands.run(cmd, user="root", cwd="/root", timeout=20)
        print(f"$ {cmd}\n  exit={r.exit_code}\n{r.stdout.strip()}\n  err={r.stderr.strip()[:200]}")
finally:
    if sb is not None:
        try: sb.kill(); print("[kill] done")
        except Exception as e: print("[kill] err", repr(e))
