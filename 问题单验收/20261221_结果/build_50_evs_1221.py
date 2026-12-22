# -*- coding: utf-8 -*-
"""12-21 多快照模板 issues-accept-1221：把 50 个成功 build 的镜像再 build 一遍，每个都挂 10G EVS 盘（/mnt）。
串行：同名 CreateTemplate 拿新 buildID -> 立即 StartTemplateBuild -> 下一个。结果落盘 builds_50_evs_1221.json。
"""
import json, os, sys, time, urllib.request, urllib.error

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
KEY = os.environ["E2B_API_KEY"]
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "successful_images_1221.json")
OUT = os.path.join(HERE, "builds_50_evs_1221.json")

TEMPLATE_NAME = "issues-accept-1221"
TEMPLATE_ID = "bb04c4bd-bd2b-4ca5-9c9e-d025fd06e5f9"
CREATE_BODY = {"name": TEMPLATE_NAME, "description": "单快照和多快照批创问题单验收",
               "gatewayID": "839fab2a-1909-4527-92df-53bb6fbf2404", "cpuCount": 2, "memoryMB": 4096,
               "labels": {"purpose": "issues-acceptance"}}
NETWORK = {"networkMode": "private", "targetProjectId": "30665b96249948a093c482fccac01fd8",
           "targetVpcId": "f3378f57-83d8-4234-b22d-4ade0019ac9e",
           "targetSubnetId": "671f3a6f-06c8-445a-830c-05bf632c87a1",
           "targetSecurityGroupIds": ["24a821a4-6729-4096-a504-aeba43435e23"]}
STORAGE = {"agentStorageMounts": [{"storageTemplateName": "10datastorge", "mountDir": "/mnt",
                                   "readOnly": False, "reuseKey": "issues-accept-1221"}]}


def build_body(image):
    return {"fromImage": image, "networkConfiguration": NETWORK,
            "invoke": {"protocol": "HTTP", "port": 49983},
            "agencies": {"runtimeAgency": "DefaultAgentArtsRuntimeAgency"},
            "livenessProbe": {"probeHandler": {"httpGet": {"path": "/health", "protocol": "HTTP", "port": 49983}},
                              "probeConfig": {"enabled": True}},
            "storageConfig": STORAGE}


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
    images = [b["image"] for b in json.load(open(SRC, encoding="utf-8"))["builds"]]
    print(f"[src] {len(images)} images from {os.path.basename(SRC)}", flush=True)
    state = []

    def save():
        tmp = OUT + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, OUT)
    save()

    # 串行：create+start 一个再下一个
    for i, img in enumerate(images, 1):
        st, resp = req("POST", "/v3/templates", CREATE_BODY)
        if st not in (200, 201, 202) or not isinstance(resp, dict) or not resp.get("buildID"):
            print(f"[#{i}] create FAIL HTTP {st} {str(resp)[:200]}", flush=True)
            state.append({"buildID": None, "image": img, "status": "create_failed", "start_http": st, "error": str(resp)[:400]})
            save(); continue
        bid = resp["buildID"]
        d = {"buildID": bid, "image": img, "status": "pending", "start_http": None, "error": None}
        state.append(d)
        st2, resp2 = req("POST", f"/v2/templates/{TEMPLATE_ID}/builds/{bid}", build_body(img))
        d["start_http"] = st2
        if st2 in (200, 201, 202, 204, 409):
            d["status"] = "building"
            print(f"[#{i}] buildID={bid} start HTTP {st2} image={img.split('/whh-poc/')[-1]}", flush=True)
        else:
            d["status"] = "start_failed"; d["error"] = json.dumps(resp2, ensure_ascii=False)[:400]
            print(f"[#{i}] buildID={bid} start FAIL HTTP {st2} {str(resp2)[:200]}", flush=True)
        save()
    print(f"[issued] total={len(state)} start_failed={sum(1 for d in state if d['status']=='start_failed')}", flush=True)

    t0 = time.time(); last = None
    while time.time() - t0 < 5400:
        st, lst = req("GET", f"/templates/builds?templateID={TEMPLATE_ID}&limit=1000")
        if st == 200 and isinstance(lst, list):
            m = {x.get("buildID"): x.get("status") for x in lst}
            for d in state:
                if d["status"] in ("ready", "error", "start_failed", "create_failed"):
                    continue
                s = m.get(d["buildID"])
                if s in ("ready", "error"):
                    d["status"] = s
            counts = tuple(sum(1 for d in state if d["status"] == s) for s in ("ready", "error", "start_failed", "create_failed"))
            busy = sum(1 for d in state if d["status"] not in ("ready", "error", "start_failed", "create_failed"))
            if (counts, busy) != last:
                print(f"[{time.time()-t0:6.1f}s] ready={counts[0]} error={counts[1]} start_failed={counts[2]} create_failed={counts[3]} in_progress={busy}", flush=True)
                last = (counts, busy); save()
            if busy == 0:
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
    print(f"[result] {OUT}", flush=True)
    sys.exit(0 if len(ready) == 50 else 3)


if __name__ == "__main__":
    main()
