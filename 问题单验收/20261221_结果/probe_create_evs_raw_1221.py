# -*- coding: utf-8 -*-
"""探 create 时挂 EVS：先直接调用 POST /v2/sandboxes（storageConfig.agentStorageMounts），
再用 E2B SDK connect 检查 /mnt。模板用旧的无盘快照 50f792a8…:ef1f11b8…。"""
import json, os, sys, urllib.request, urllib.error
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
KEY = os.environ["E2B_API_KEY"]
REF = "50f792a8-08ae-404f-b287-1b3b126c258d:ef1f11b8-4e25-4c3d-9bc7-fd403aa1f58a"

def raw(method, path, body=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method,
                               headers={"X-Api-Key": KEY, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            t = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(t) if t.strip() else None)
    except urllib.error.HTTPError as e:
        t = e.read().decode("utf-8", "replace")
        try: return e.code, json.loads(t)
        except Exception: return e.code, t

cfg = {"agentStorageMounts": [{"storageTemplateName": "10datastorge", "mountDir": "/mnt",
                               "readOnly": False, "reuseKey": "probe-evs"}]}
body = {"templateID": REF, "timeout": 300, "metadata": {"probe-evs": "v1"}, "storageConfig": cfg}
st, r = raw("POST", "/v2/sandboxes", body)
print("POST /v2/sandboxes ->", st, json.dumps(r, ensure_ascii=False)[:600] if isinstance(r, dict) else str(r)[:400])
sid = r.get("sandboxID") if isinstance(r, dict) else None
if not sid and isinstance(r, dict):
    print("keys:", list(r.keys()))
if sid:
    os.environ["E2B_API_URL"] = BASE
    os.environ["E2B_SANDBOX_URL"] = "https://agent-gateway-xzh-haztsztbmi.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
    from e2b import Sandbox
    sb = None
    try:
        sb = Sandbox.connect(sid)
        print("connected", sid)
        for cmd in ["df -hT /mnt", "lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT"]:
            o = sb.commands.run(cmd, user="root", cwd="/root", timeout=20)
            print(f"$ {cmd}\n{o.stdout.strip()}")
        sb.kill(); print("[kill] done")
    except Exception as e:
        print("connect/verify err:", repr(e))
        try: raw("DELETE", f"/sandboxes/{sid}")
        except Exception: pass
