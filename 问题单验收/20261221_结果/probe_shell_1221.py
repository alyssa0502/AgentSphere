# -*- coding: utf-8 -*-
"""查看新模板沙箱的默认 shell（/bin/sh 指向、root 登录 shell）。"""
import os, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.environ["E2B_API_URL"] = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
os.environ["E2B_SANDBOX_URL"] = "https://agent-gateway-xzh-haztsztbmi.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
from e2b import Sandbox

sb = None
try:
    sb = Sandbox.create(template="50f792a8-08ae-404f-b287-1b3b126c258d:ef1f11b8-4e25-4c3d-9bc7-fd403aa1f58a", timeout=300)
    for cmd in [
        "getent passwd root",
        "ls -l /bin/sh; readlink -f /bin/sh",
        "echo $SHELL; echo $0",
        "ls -l /bin/bash /bin/dash /bin/busybox 2>&1",
        "echo sh-ok-via-envd",
    ]:
        r = sb.commands.run(cmd, user="root", cwd="/root", timeout=15)
        print(f"$ {cmd}\n  exit={r.exit_code} out={r.stdout.strip()!r} err={r.stderr.strip()[:200]!r}")
finally:
    if sb is not None:
        try: sb.kill(); print("[kill] done")
        except Exception as e: print("[kill] err", repr(e))
