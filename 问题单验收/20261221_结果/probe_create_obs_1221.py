# -*- coding: utf-8 -*-
"""判断 create API 的 storageConfig 字段是否被后端处理：发 OBS 挂载（不存在的桶），看是否报错/回显。"""
import json, os, sys, time, urllib.request, urllib.error
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
KEY = os.environ["E2B_API_KEY"]
REF = "50f792a8-08ae-404f-b287-1b3b126c258d:ef1f11b8-4e25-4c3d-9bc7-fd403aa1f58a"

def raw(method, path, body=None, timeout=45):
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
    except Exception as e:
        return "EXC", repr(e)

body = {"templateID": REF, "timeout": 60,
        "storageConfig": {"obsMounts": [{"bucket": "zz-nonexistent-bucket-xyz-1221", "mountDir": "/mnt"}]}}
st, r = raw("POST", "/v2/sandboxes", body)
print("OBS create ->", st, json.dumps(r, ensure_ascii=False)[:400] if isinstance(r, dict) else str(r)[:300])
sid = r.get("sandboxID") if isinstance(r, dict) else None
if sid:
    time.sleep(1)
    gst, g = raw("GET", f"/sandboxes/{sid}")
    print("GET storageConfig:", json.dumps((g or {}).get("storageConfig"), ensure_ascii=False) if isinstance(g, dict) else g)
    print("GET metadata:", json.dumps((g or {}).get("metadata"), ensure_ascii=False) if isinstance(g, dict) else "")
    raw("DELETE", f"/sandboxes/{sid}")
