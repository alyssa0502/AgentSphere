# -*- coding: utf-8 -*-
"""12-21 问题单验收：串行更新模板 issues-accept-1221 49 次，生成 49 个 build。

约束（实测）：StartTemplateBuild 只接受模板「最新签发」的 buildID，
所以必须逐个串行：CreateTemplate(同名)拿新 buildID -> 立即 StartTemplateBuild -> 再下一个。
（前一个 build 还在 building 时允许下发下一个，服务端并行构建。）
结果增量写 builds_49_serial_1221.json。
"""
import csv, json, os, random, sys, time, urllib.request, urllib.error

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
KEY = os.environ["E2B_API_KEY"]
HERE = os.path.dirname(os.path.abspath(__file__))
CSV_PATH = r"C:\Users\Administrator\Desktop\问题单验收\whh-poc镜像清单_cn-north-4.csv"
OUT_JSON = os.path.join(HERE, "builds_49_serial_1221.json")

TEMPLATE_NAME = "issues-accept-1221"
TEMPLATE_ID = "bb04c4bd-bd2b-4ca5-9c9e-d025fd06e5f9"
# 已下发的 2 个更新（探测串行约束时生成）
PREISSUED = [
    ("ed6dfb7b-d478-467a-b8d7-45245e2c6cb9", "swr.cn-north-4.myhuaweicloud.com/whh-poc/namanjain12/coveragepy_final:latest"),
    ("f8400133-d47c-495c-8a1f-a4213b8b7aa1", "swr.cn-north-4.myhuaweicloud.com/whh-poc/namanjain12/pyramid_final:latest"),
]
# 首次建模板用过的镜像；tornado_final 已知 flatten 构建失败（NA.95001），排除
EXCLUDE = {
    "swr.cn-north-4.myhuaweicloud.com/whh-poc/swerebench/sweb.eval.x86_64.astropy_1776_pyvo-613:latest",
    "swr.cn-north-4.myhuaweicloud.com/whh-poc/namanjain12/tornado_final:latest",
    PREISSUED[0][1], PREISSUED[1][1],
}
CREATE_BODY = {
    "name": TEMPLATE_NAME,
    "description": "单快照和多快照批创问题单验收",
    "gatewayID": "839fab2a-1909-4527-92df-53bb6fbf2404",
    "cpuCount": 2,
    "memoryMB": 4096,
    "labels": {"purpose": "issues-acceptance"},
}
NETWORK = {
    "networkMode": "private",
    "targetProjectId": "30665b96249948a093c482fccac01fd8",
    "targetVpcId": "f3378f57-83d8-4234-b22d-4ade0019ac9e",
    "targetSubnetId": "671f3a6f-06c8-445a-830c-05bf632c87a1",
    "targetSecurityGroupIds": ["24a821a4-6729-4096-a504-aeba43435e23"],
}


def build_body(image):
    return {
        "fromImage": image,
        "networkConfiguration": NETWORK,
        "invoke": {"protocol": "HTTP", "port": 49983},
        "agencies": {"runtimeAgency": "DefaultAgentArtsRuntimeAgency"},
        "livenessProbe": {
            "probeHandler": {"httpGet": {"path": "/health", "protocol": "HTTP", "port": 49983}},
            "probeConfig": {"enabled": True},
        },
        "storageConfig": {},
    }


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


def main():
    rows = list(csv.DictReader(open(CSV_PATH, encoding="utf-8-sig")))
    pool = [r["拉取地址"] for r in rows if r["拉取地址"] not in EXCLUDE]
    random.seed()
    need = 49 - len(PREISSUED)
    images = random.sample(pool, need)
    print(f"[images] pool={len(pool)} preissued={len(PREISSUED)} need={need}", flush=True)

    state = []
    by_id = {}
    for bid, img in PREISSUED:
        d = {"buildID": bid, "image": img, "status": "building", "start_http": 202, "error": None}
        state.append(d); by_id[bid] = d

    def save():
        tmp = OUT_JSON + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, OUT_JSON)

    save()

    # 串行：一个 create+start 完成后再下一个
    for i, img in enumerate(images, start=len(PREISSUED) + 1):
        st, resp = req("POST", "/v3/templates", CREATE_BODY)
        if st not in (200, 201, 202) or not isinstance(resp, dict) or not resp.get("buildID"):
            print(f"[#{i}] create FAIL HTTP {st} {str(resp)[:300]}", flush=True)
            state.append({"buildID": None, "image": img, "status": "create_failed", "start_http": st, "error": str(resp)[:500]})
            save(); continue
        bid = resp["buildID"]
        d = {"buildID": bid, "image": img, "status": "pending", "start_http": None, "error": None}
        state.append(d); by_id[bid] = d
        if resp.get("templateID") != TEMPLATE_ID:
            d["status"] = "create_failed"; d["error"] = "templateID mismatch"
            print(f"[#{i}] templateID mismatch {resp.get('templateID')}", flush=True); save(); continue
        st2, resp2 = req("POST", f"/v2/templates/{TEMPLATE_ID}/builds/{bid}", build_body(img))
        d["start_http"] = st2
        if st2 in (200, 201, 202, 204, 409):
            d["status"] = "building"
            print(f"[#{i}] buildID={bid} start HTTP {st2} image={img.split('/whh-poc/')[-1]}", flush=True)
        else:
            d["status"] = "start_failed"; d["error"] = json.dumps(resp2, ensure_ascii=False)[:500]
            print(f"[#{i}] buildID={bid} start FAIL HTTP {st2} {str(resp2)[:300]}", flush=True)
        save()
    print(f"[issued] total={len(state)} start_failed={sum(1 for d in state if d['status']=='start_failed')}", flush=True)

    # 轮询全部构建到终态
    t0 = time.time()
    last_summary = None
    while time.time() - t0 < 5400:
        st, lst = req("GET", f"/templates/builds?templateID={TEMPLATE_ID}&limit=1000")
        if st == 200 and isinstance(lst, list):
            m = {x.get("buildID"): x for x in lst}
            for d in state:
                if d["status"] in ("ready", "error", "start_failed", "create_failed"):
                    continue
                row = m.get(d["buildID"])
                if row and row.get("status") in ("ready", "error", "building", "waiting"):
                    d["status"] = row["status"]
            summary = tuple(sum(1 for d in state if d["status"] == s) for s in ("ready", "error", "start_failed", "create_failed")) + \
                      (sum(1 for d in state if d["status"] in ("pending", "waiting", "building")),)
            if summary != last_summary:
                print(f"[{time.time()-t0:6.1f}s] ready={summary[0]} error={summary[1]} start_failed={summary[2]} create_failed={summary[3]} in_progress={summary[4]}", flush=True)
                last_summary = summary; save()
            if summary[4] == 0:
                break
        else:
            print(f"[poll] list HTTP {st} {str(lst)[:200]}", flush=True)
        time.sleep(10)
    save()

    ready = [d for d in state if d["status"] == "ready"]
    bad = [d for d in state if d["status"] != "ready"]
    print(f"\n=== DONE total={len(state)} ready={len(ready)} bad={len(bad)} elapsed={time.time()-t0:.0f}s ===", flush=True)
    for d in bad:
        print("  FAIL", d["status"], d["buildID"], d.get("error"), d["image"], flush=True)
    print(f"[result] {OUT_JSON}", flush=True)
    sys.exit(0 if len(ready) == 49 else 3)


if __name__ == "__main__":
    main()
