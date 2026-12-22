# -*- coding: utf-8 -*-
"""再试：v1 /sandboxes + X-Project-Id 头 + storageConfig.agentStorageMounts。"""
import json, os, sys, time, urllib.request, urllib.error
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
KEY = os.environ["E2B_API_KEY"]
REF = "50f792a8-08ae-404f-b287-1b3b126c258d:ef1f11b8-4e25-4c3d-9bc7-fd403aa1f58a"
PID = "30665b96249948a093c482fccac01fd8"

def raw(method, path, body=None, hdr=None, timeout=45):
    data = json.dumps(body).encode() if body is not None else None
    h = {"X-Api-Key": KEY, "Content-Type": "application/json"}
    h.update(hdr or {})
    r = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            t = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(t) if t.strip() else None)
    except urllib.error.HTTPError as e:
        t = e.read().decode("utf-8", "replace")
        try: return e.code, json.loads(t)
        except Exception: return e.code, t

CFG = {"agentStorageMounts": [{"storageTemplateName": "10datastorge", "mountDir": "/mnt",
                               "readOnly": False, "reuseKey": "issues-single-1221"}]}
for path, hdr in [("/sandboxes", {"X-Project-Id": PID}), ("/v2/sandboxes", {"X-Project-Id": PID})]:
    body = {"templateID": REF, "timeout": 120, "metadata": {"issues-single-1221": "probe-v1"}, "storageConfig": CFG}
    st, r = raw("POST", path, body, hdr)
    sid = r.get("sandboxID") if isinstance(r, dict) else None
    print(path, "->", st, str(r)[:200])
    if sid:
        time.sleep(1)
        gst, g = raw("GET", f"/sandboxes/{sid}")
        print("  GET storageConfig:", json.dumps((g or {}).get("storageConfig"), ensure_ascii=False) if isinstance(g, dict) else g)
        os.environ["E2B_API_URL"] = BASE
        os.environ["E2B_SANDBOX_URL"] = "https://agent-gateway-xzh-haztsztbmi.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
        from e2b import Sandbox
        try:
            sb = Sandbox.connect(sid)
            o = sb.commands.run("lsblk -nr -o NAME,SIZE,MOUNTPOINT | grep -E 'vdc' || echo NO_Vdc", user="root", cwd="/root", timeout=15)
            print("  lsblk:", o.stdout.strip())
            sb.kill()
        except Exception as e:
            print("  err", repr(e)); raw("DELETE", f"/sandboxes/{sid}")
