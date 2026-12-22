"""12-21 问题单验收：创建模板 + 启动构建（StartTemplateBuild）全流程测试。

必改区：TEMPLATE_NAME / IMAGE / NETWORK（项目、VPC、子网、安全组、网关）。
API Key 只从环境变量 E2B_API_KEY 读取，不落盘。
"""
import json, os, sys, time, urllib.request, urllib.error

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
KEY = os.environ["E2B_API_KEY"]

TEMPLATE_NAME = "issues-accept-1221"
DESCRIPTION = "单快照和多快照批创问题单验收"
IMAGE = "swr.cn-north-4.myhuaweicloud.com/whh-poc/swerebench/sweb.eval.x86_64.astropy_1776_pyvo-613:latest"
GATEWAY_ID = "839fab2a-1909-4527-92df-53bb6fbf2404"   # agent-gateway-xzh
NETWORK = {
    "networkMode": "private",
    "targetProjectId": "30665b96249948a093c482fccac01fd8",
    "targetVpcId": "f3378f57-83d8-4234-b22d-4ade0019ac9e",      # vpc-sandbox-test
    "targetSubnetId": "671f3a6f-06c8-445a-830c-05bf632c87a1",   # subnet-85cb
    "targetSecurityGroupIds": ["24a821a4-6729-4096-a504-aeba43435e23"],  # Sys-default
}


def req(method, path, body=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method, headers={
        "X-Api-Key": KEY, "Content-Type": "application/json"})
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


def step(name, method, path, body=None):
    print(f"\n>>> {name}: {method} {path}", flush=True)
    if body is not None:
        print("    body:", json.dumps(body, ensure_ascii=False), flush=True)
    status, resp = req(method, path, body)
    print(f"<<< HTTP {status}: {json.dumps(resp, ensure_ascii=False)[:2000]}", flush=True)
    return status, resp


# 1) 创建模板
st, tpl = step("CreateTemplate", "POST", "/v3/templates", {
    "name": TEMPLATE_NAME,
    "description": DESCRIPTION,
    "gatewayID": GATEWAY_ID,
    "cpuCount": 2,
    "memoryMB": 4096,
    "labels": {"purpose": "issues-acceptance"},
})
if st not in (200, 201, 202) or not isinstance(tpl, dict) or not tpl.get("templateID"):
    sys.exit(f"CreateTemplate failed: {st} {tpl}")

tid, bid = tpl["templateID"], tpl["buildID"]
print(f"\n== templateID={tid}  buildID={bid}", flush=True)

# 2) 启动构建
st, resp = step("StartTemplateBuild", "POST", f"/v2/templates/{tid}/builds/{bid}", {
    "fromImage": IMAGE,
    "networkConfiguration": NETWORK,
    "invoke": {"protocol": "HTTP", "port": 49983},
    "agencies": {"runtimeAgency": "DefaultAgentArtsRuntimeAgency"},
    "livenessProbe": {
        "probeHandler": {"httpGet": {"path": "/health", "protocol": "HTTP", "port": 49983}},
        "probeConfig": {"enabled": True},
    },
    "storageConfig": {},
})
if st not in (200, 201, 202, 204):
    sys.exit(f"StartTemplateBuild failed: {st} {resp}")

# 3) 轮询构建状态
print("\n>>> polling build status ...", flush=True)
last = None
t0 = time.time()
while time.time() - t0 < 900:
    st, s = req("GET", f"/templates/{tid}/builds/{bid}/status")
    if isinstance(s, dict):
        cur = s.get("status")
        if cur != last or st != 200:
            print(f"[{time.time()-t0:6.1f}s] HTTP {st} status={cur} reason={json.dumps(s.get('reason'), ensure_ascii=False)[:800]}", flush=True)
            last = cur
        if cur in ("ready", "error"):
            print("\n=== FINAL ===")
            print(f"templateID={tid}\nbuildID={bid}\nstatus={cur}")
            if s.get("reason"):
                print("reason:", json.dumps(s.get("reason"), ensure_ascii=False)[:4000])
            print("logRows:", json.dumps((s.get("logEntries") or [])[-15:], ensure_ascii=False)[:3000])
            sys.exit(0 if cur == "ready" else 2)
    else:
        print(f"[{time.time()-t0:6.1f}s] HTTP {st} {str(s)[:500]}", flush=True)
    time.sleep(5)

sys.exit("poll timeout")
