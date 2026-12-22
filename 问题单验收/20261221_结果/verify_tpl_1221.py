# -*- coding: utf-8 -*-
"""12-21 用新模板 issues-accept-1221 创建沙箱并验证可用性。"""
import os, sys, time, json

API = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
GW = "https://agent-gateway-xzh-haztsztbmi.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
TEMPLATE = "bb04c4bd-bd2b-4ca5-9c9e-d025fd06e5f9"
SNAP = "0e9128b8-a9ff-4d01-b1cd-93a51bd54041"
REF = f"{TEMPLATE}:{SNAP}"

os.environ["E2B_API_URL"] = API
os.environ["E2B_SANDBOX_URL"] = GW
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from e2b import Sandbox  # noqa: E402

sb = None
ok = False
try:
    t0 = time.time()
    sb = Sandbox.create(template=REF, timeout=600)
    print(f"[create] OK sid={sb.sandbox_id} elapsed={time.time()-t0:.2f}s gw={GW}", flush=True)
    sid = sb.sandbox_id

    info = sb.get_info()
    print(f"[info] templateId={getattr(info,'template_id',None)} state={getattr(info,'state',None)} "
          f"envd={getattr(info,'envd_version',None)} startedAt={getattr(info,'started_at',None)}", flush=True)

    r = sb.commands.run("echo verify-ok && hostname && uname -m && id -un && pwd", user="root", cwd="/root")
    print(f"[echo] exit={r.exit_code} stdout={r.stdout.strip()!r} stderr={r.stderr[:200]!r}", flush=True)
    echo_ok = r.exit_code == 0 and "verify-ok" in r.stdout

    r2 = sb.commands.run("ls -d /testbed /opt/conda /root 2>/dev/null; ls /testbed 2>/dev/null | head -5", user="root", cwd="/root")
    print(f"[rootfs] exit={r2.exit_code} stdout={r2.stdout.strip()!r}", flush=True)

    ok = echo_ok
    print(f"\n=== RESULT: {'PASS' if ok else 'FAIL'} (sid={sid}) ===")
finally:
    if sb is not None:
        try:
            sb.kill()
            print("[kill] done", flush=True)
        except Exception as e:
            print("[kill] err", repr(e), flush=True)
sys.exit(0 if ok else 1)
