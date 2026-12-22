# -*- coding: utf-8 -*-
"""探 CreateSandbox 的 create 时 EVS 挂载字段名：对候选字段发非法 storageTemplateName，
若字段被识别应 400 校验失败；201 且 GET storageConfig={} 说明被静默忽略。"""
import json, os, sys, time, urllib.request, urllib.error
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
KEY = os.environ["E2B_API_KEY"]
REF = "50f792a8-08ae-404f-b287-1b3b126c258d:ef1f11b8-4e25-4c3d-9bc7-fd403aa1f58a"

def raw(method, path, body=None, timeout=30):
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

ITEM = {"storageTemplateName": "zz-nonexistent-template", "mountDir": "/mnt", "readOnly": False, "reuseKey": "probe-evs"}
KEYS = ["agentStorageMounts", "agentStorages", "agentStorage", "agentStorageTemplates", "storageTemplateMounts",
        "storageTemplates", "agentStorageTemplateMounts", "evsMounts", "evs", "dataDisks", "dataDiskMounts",
        "disks", "volumes", "persistentVolumes", "agentDisks"]
for scope in ("storageConfig", "top"):
    for k in KEYS:
        body = {"templateID": REF, "timeout": 30, "metadata": {"probe-evs": "v1"}}
        if scope == "storageConfig":
            body["storageConfig"] = {k: [ITEM]}
        else:
            body[k] = [ITEM]
        st, r = raw("POST", "/v2/sandboxes", body)
        sid = r.get("sandboxID") if isinstance(r, dict) else None
        sc = ""
        if sid:
            gst, g = raw("GET", f"/sandboxes/{sid}")
            sc = json.dumps((g or {}).get("storageConfig"), ensure_ascii=False) if isinstance(g, dict) else ""
            raw("DELETE", f"/sandboxes/{sid}")
        msg = json.dumps(r, ensure_ascii=False)[:160] if isinstance(r, dict) else str(r)[:160]
        print(f"{scope:13s} {k:28s} HTTP {st} sc={sc[:120]} {'' if st==201 else msg}", flush=True)
