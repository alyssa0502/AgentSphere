# -*- coding: utf-8 -*-
"""诊断：raw POST /v2/sandboxes 带 storageConfig.agentStorageMounts 后，看 GET /sandboxes/{id} 回显与挂载情况。"""
import json, os, sys, time, urllib.request, urllib.error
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
st, r = raw("POST", "/v2/sandboxes", {"templateID": REF, "timeout": 180,
                                      "metadata": {"probe-evs": "v1"}, "storageConfig": cfg})
print("create", st, str(r)[:300])
sid = r.get("sandboxID")
if sid:
    for i in range(3):
        time.sleep(1)
        gst, g = raw("GET", f"/sandboxes/{sid}")
        print(f"GET[{i}] {gst}:", json.dumps(g, ensure_ascii=False)[:1200])
    os.environ["E2B_API_URL"] = BASE
    os.environ["E2B_SANDBOX_URL"] = "https://agent-gateway-xzh-haztsztbmi.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
    from e2b import Sandbox
    try:
        sb = Sandbox.connect(sid)
        for cmd in ["lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT", "df -hT /mnt", "grep ' /mnt ' /proc/self/mountinfo"]:
            o = sb.commands.run(cmd, user="root", cwd="/root", timeout=15)
            print(f"$ {cmd}\n{o.stdout.strip()}")
        sb.kill()
    except Exception as e:
        print("err", repr(e))
    raw("DELETE", f"/sandboxes/{sid}")
