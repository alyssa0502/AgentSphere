# -*- coding: utf-8 -*-
"""12-21 更新单快照模板 issues-single-1221：新增 build，挂接 10G EVS 盘（storageConfig.agentStorageMounts，/mnt）。"""
import json, os, sys, time, urllib.request, urllib.error

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
KEY = os.environ["E2B_API_KEY"]
NAME = "issues-single-1221"
TID_EXPECT = "50f792a8-08ae-404f-b287-1b3b126c258d"
DESCRIPTION = "单快照问题单验收"
IMAGE = "swr.cn-north-4.myhuaweicloud.com/whh-poc/swerebench/sweb.eval.x86_64.hynek_1776_structlog-478:latest"
NETWORK = {"networkMode": "private", "targetProjectId": "30665b96249948a093c482fccac01fd8",
           "targetVpcId": "f3378f57-83d8-4234-b22d-4ade0019ac9e",
           "targetSubnetId": "671f3a6f-06c8-445a-830c-05bf632c87a1",
           "targetSecurityGroupIds": ["24a821a4-6729-4096-a504-aeba43435e23"]}
STORAGE = {"agentStorageMounts": [{"storageTemplateName": "10datastorge", "mountDir": "/mnt", "readOnly": False, "reuseKey": "issues-single-1221"}]}


def req(method, path, body=None, timeout=60):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method, headers={
        "X-Api-Key": KEY, "Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(raw) if raw.strip() else None)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw


st, tpl = req("POST", "/v3/templates", {
    "name": NAME, "description": DESCRIPTION, "gatewayID": "839fab2a-1909-4527-92df-53bb6fbf2404",
    "cpuCount": 2, "memoryMB": 4096, "labels": {"purpose": "issues-acceptance"}})
print(f"[update/create] HTTP {st} {json.dumps(tpl, ensure_ascii=False)}", flush=True)
if st not in (200, 201, 202) or not isinstance(tpl, dict) or not tpl.get("buildID"):
    sys.exit(2)
if tpl.get("templateID") != TID_EXPECT:
    print("templateID mismatch!", tpl.get("templateID")); sys.exit(2)
tid, bid = tpl["templateID"], tpl["buildID"]

st, r = req("POST", f"/v2/templates/{tid}/builds/{bid}", {
    "fromImage": IMAGE, "networkConfiguration": NETWORK,
    "invoke": {"protocol": "HTTP", "port": 49983},
    "agencies": {"runtimeAgency": "DefaultAgentArtsRuntimeAgency"},
    "livenessProbe": {"probeHandler": {"httpGet": {"path": "/health", "protocol": "HTTP", "port": 49983}},
                      "probeConfig": {"enabled": True}},
    "storageConfig": STORAGE})
print(f"[start] HTTP {st} {json.dumps(r, ensure_ascii=False)[:500]}", flush=True)
if st not in (200, 201, 202, 204):
    sys.exit(2)

t0 = time.time(); last = None
while time.time() - t0 < 900:
    st, s = req("GET", f"/templates/{tid}/builds/{bid}/status")
    if isinstance(s, dict):
        cur = s.get("status")
        if cur != last:
            print(f"[{time.time()-t0:6.1f}s] status={cur}", flush=True); last = cur
        if cur in ("ready", "error"):
            if cur != "ready":
                print("reason:", json.dumps(s.get("reason"), ensure_ascii=False)[:1500], flush=True)
            out = {"templateID": tid, "buildID": bid, "name": NAME, "description": DESCRIPTION,
                   "image": IMAGE, "status": cur, "storageConfig": STORAGE}
            p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "template_single_evs_1221.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(out, f, ensure_ascii=False, indent=2)
            print("\n=== FINAL ===")
            print(f"templateID={tid}\nbuildID={bid}\nstatus={cur}\nstorageConfig={json.dumps(STORAGE, ensure_ascii=False)}")
            sys.exit(0 if cur == "ready" else 2)
    else:
        print(f"[{time.time()-t0:6.1f}s] HTTP {st} {str(s)[:300]}", flush=True)
    time.sleep(5)
sys.exit("timeout")
