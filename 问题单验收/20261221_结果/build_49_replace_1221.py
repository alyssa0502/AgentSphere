# -*- coding: utf-8 -*-
"""12-21 补建：对 issues-accept-1221 的失败 build 用新镜像串行重试，直到模板下 ready 的 build 总数达到 50
（初始 build 0e9128b8 + 49 个更新 build）。成功后写 successful_images_1221.json/.txt。
"""
import csv, json, os, random, sys, time, urllib.request, urllib.error

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
KEY = os.environ["E2B_API_KEY"]
HERE = os.path.dirname(os.path.abspath(__file__))
CSV_PATH = r"C:\Users\Administrator\Desktop\问题单验收\whh-poc镜像清单_cn-north-4.csv"
PREV_JSON = os.path.join(HERE, "builds_49_serial_1221.json")
REPL_JSON = os.path.join(HERE, "builds_49_replacement_1221.json")
OUT_JSON = os.path.join(HERE, "successful_images_1221.json")
OUT_TXT = os.path.join(HERE, "successful_images_1221.txt")

TEMPLATE_ID = "bb04c4bd-bd2b-4ca5-9c9e-d025fd06e5f9"
TARGET_TOTAL_READY = 50
INITIAL = {"buildID": "0e9128b8-a9ff-4d01-b1cd-93a51bd54041",
           "image": "swr.cn-north-4.myhuaweicloud.com/whh-poc/swerebench/sweb.eval.x86_64.astropy_1776_pyvo-613:latest"}
CREATE_BODY = {"name": "issues-accept-1221", "description": "单快照和多快照批创问题单验收",
               "gatewayID": "839fab2a-1909-4527-92df-53bb6fbf2404", "cpuCount": 2, "memoryMB": 4096,
               "labels": {"purpose": "issues-acceptance"}}
NETWORK = {"networkMode": "private", "targetProjectId": "30665b96249948a093c482fccac01fd8",
           "targetVpcId": "f3378f57-83d8-4234-b22d-4ade0019ac9e",
           "targetSubnetId": "671f3a6f-06c8-445a-830c-05bf632c87a1",
           "targetSecurityGroupIds": ["24a821a4-6729-4096-a504-aeba43435e23"]}
BAD_PREFIX = ("namanjain12/",)   # 该命名空间镜像全部 flatten 失败（NA.95001）


def build_body(image):
    return {"fromImage": image, "networkConfiguration": NETWORK,
            "invoke": {"protocol": "HTTP", "port": 49983},
            "agencies": {"runtimeAgency": "DefaultAgentArtsRuntimeAgency"},
            "livenessProbe": {"probeHandler": {"httpGet": {"path": "/health", "protocol": "HTTP", "port": 49983}},
                              "probeConfig": {"enabled": True}},
            "storageConfig": {}}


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


def fetch_status_map():
    st, lst = req("GET", f"/templates/builds?templateID={TEMPLATE_ID}&limit=1000")
    if st == 200 and isinstance(lst, list):
        return {x.get("buildID"): x.get("status") for x in lst}
    print(f"[warn] list HTTP {st} {str(lst)[:200]}", flush=True)
    return None


def main():
    prev = json.load(open(PREV_JSON, encoding="utf-8"))
    all_rows = prev[:]
    used = {INITIAL["image"]} | {x["image"] for x in prev}

    # 等上一轮剩余的 building 到终态
    print("[wait] waiting previous batch terminal ...", flush=True)
    t0 = time.time()
    while time.time() - t0 < 3600:
        m = fetch_status_map()
        if m is not None:
            busy = False
            for x in all_rows:
                if x["status"] not in ("ready", "error", "start_failed", "create_failed"):
                    s = m.get(x["buildID"])
                    if s in ("ready", "error"):
                        x["status"] = s
                    if x["status"] not in ("ready", "error", "start_failed", "create_failed"):
                        busy = True
            if not busy:
                break
        time.sleep(10)
    ready_updates = [x for x in all_rows if x["status"] == "ready"]
    print(f"[state] updates ready={len(ready_updates)} total_ready_with_initial={len(ready_updates)+1}", flush=True)

    # 补建循环
    repl = []
    round_no = 0
    while len(ready_updates) + 1 < TARGET_TOTAL_READY:
        round_no += 1
        need = TARGET_TOTAL_READY - 1 - len(ready_updates)
        rows = list(csv.DictReader(open(CSV_PATH, encoding="utf-8-sig")))
        pool = [r["拉取地址"] for r in rows
                if r["拉取地址"] not in used and not any(p in r["拉取地址"] for p in BAD_PREFIX)]
        print(f"\n[round {round_no}] need={need} pool={len(pool)}", flush=True)
        if len(pool) < need:
            print("[fatal] image pool exhausted", flush=True); break
        random.seed()
        picks = random.sample(pool, need)
        new_rows = []
        # 串行：CreateTemplate -> 立即 StartTemplateBuild -> 下一个
        for img in picks:
            used.add(img)
            st, resp = req("POST", "/v3/templates", CREATE_BODY)
            if st not in (200, 201, 202) or not isinstance(resp, dict) or not resp.get("buildID"):
                print(f"  create FAIL HTTP {st} {str(resp)[:200]}", flush=True)
                new_rows.append({"buildID": None, "image": img, "status": "create_failed", "start_http": st, "error": str(resp)[:400]})
                continue
            bid = resp["buildID"]
            st2, resp2 = req("POST", f"/v2/templates/{TEMPLATE_ID}/builds/{bid}", build_body(img))
            d = {"buildID": bid, "image": img, "status": "building" if st2 in (200, 201, 202, 204, 409) else "start_failed",
                 "start_http": st2, "error": None if st2 in (200, 201, 202, 204, 409) else str(resp2)[:400]}
            new_rows.append(d)
            print(f"  issued buildID={bid} start HTTP {st2} image={img.split('/whh-poc/')[-1]}", flush=True)
        repl.extend(new_rows); all_rows.extend(new_rows)
        with open(REPL_JSON, "w", encoding="utf-8") as f:
            json.dump(repl, f, ensure_ascii=False, indent=2)

        print("[poll] waiting replacement builds ...", flush=True)
        t0 = time.time(); last = None
        while time.time() - t0 < 3600:
            m = fetch_status_map()
            if m is not None:
                busy = 0
                for x in new_rows:
                    if x["status"] in ("building", "pending", "waiting"):
                        s = m.get(x["buildID"])
                        if s in ("ready", "error"):
                            x["status"] = s
                        else:
                            busy += 1
                if (busy,) != last:
                    print(f"  [{time.time()-t0:6.1f}s] in_progress={busy} ready={sum(1 for x in new_rows if x['status']=='ready')} error={sum(1 for x in new_rows if x['status']=='error')}", flush=True)
                    last = (busy,)
                if busy == 0:
                    break
            time.sleep(10)
        ready_updates = [x for x in all_rows if x["status"] == "ready"]
        print(f"[after round {round_no}] updates ready={len(ready_updates)} total={len(ready_updates)+1}", flush=True)
        for x in new_rows:
            if x["status"] != "ready":
                print("  FAIL", x["status"], x["buildID"], x.get("error"), x["image"], flush=True)

    # 写成功记录（初始 + 49 个更新 = 50）
    ok_list = [INITIAL] + [{"buildID": x["buildID"], "image": x["image"]} for x in all_rows if x["status"] == "ready"]
    out = {"templateID": TEMPLATE_ID, "templateName": "issues-accept-1221",
           "description": "单快照和多快照批创问题单验收", "totalReady": len(ok_list),
           "builds": ok_list}
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    with open(OUT_TXT, "w", encoding="utf-8") as f:
        f.write(f"模板 issues-accept-1221  {TEMPLATE_ID}  成功 build {len(ok_list)} 个（含初始 build）\n")
        f.write("buildID\timage\n")
        for x in ok_list:
            f.write(f"{x['buildID']}\t{x['image']}\n")
    print(f"\n=== FINAL total_ready={len(ok_list)} (target {TARGET_TOTAL_READY}) ===", flush=True)
    print(f"[result] {OUT_JSON}\n[result] {OUT_TXT}", flush=True)
    sys.exit(0 if len(ok_list) == TARGET_TOTAL_READY else 3)


if __name__ == "__main__":
    main()
