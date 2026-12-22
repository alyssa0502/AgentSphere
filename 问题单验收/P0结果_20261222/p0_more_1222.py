# -*- coding: utf-8 -*-
"""P0 第二批：B1(等待后复用+数据延续) / 释放延迟 / A1 默认挂载点 / A7 多盘校验 / A9 命名边界。"""
import json, os, sys, time, urllib.request, urllib.error
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.environ["E2B_API_URL"] = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
os.environ["E2B_SANDBOX_URL"] = "https://agent-gateway-xzh-haztsztbmi.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
from e2b import Sandbox
BASE = os.environ["E2B_API_URL"]
KEY = os.environ["E2B_API_KEY"]
SINGLE_TPL = "50f792a8-08ae-404f-b287-1b3b126c258d"
NEW_REF = SINGLE_TPL + ":6b1325e6-0a35-41c1-bd1e-d5fb43c3d48d"
META_KEY = "issues-single-1221"
IMAGE = "swr.cn-north-4.myhuaweicloud.com/whh-poc/swerebench/sweb.eval.x86_64.hynek_1776_structlog-478:latest"
NETWORK = {"networkMode": "private", "targetProjectId": "30665b96249948a093c482fccac01fd8",
           "targetVpcId": "f3378f57-83d8-4234-b22d-4ade0019ac9e",
           "targetSubnetId": "671f3a6f-06c8-445a-830c-05bf632c87a1",
           "targetSecurityGroupIds": ["24a821a4-6729-4096-a504-aeba43435e23"]}
TAG = time.strftime("%m%d%H%M%S")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "p0_more_results_1222.json")
R = {"tag": TAG}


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


def sb_info(sid):
    st, g = raw("GET", f"/sandboxes/{sid}")
    if isinstance(g, dict):
        return {"state": g.get("state"), "metadata": g.get("metadata"), "storageConfig": g.get("storageConfig")}
    return {"http": st, "body": str(g)[:300]}


def run(sb, cmd, t=20):
    try:
        return sb.commands.run(cmd, user="root", cwd="/root", timeout=t).stdout.strip()
    except Exception as e:
        return f"<ERR {type(e).__name__}: {str(e)[:150]}>"


def kill(sb):
    try: sb.kill(); return True
    except Exception as e: return f"err {e}"


def save():
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(R, f, ensure_ascii=False, indent=2)


def create(ref, md, timeout=300):
    return Sandbox.create(template=ref, timeout=timeout, metadata=md)


def wait_recreate(ref, md, max_wait=120, step=1.0):
    t0 = time.time(); errs = []
    while time.time() - t0 < max_wait:
        try:
            sb = create(ref, md, timeout=300)
            return round(time.time() - t0, 2), sb, errs
        except Exception as e:
            errs.append(str(e)[:160]); time.sleep(step)
    return None, None, errs


def test_b1_wait():
    print("\n=== B1(wait) retain/reuse data ===", flush=True)
    key = f"p0-b1w-{TAG}"; md = {META_KEY: key}
    rec = {"key": key}; sb = None; sb2 = None
    try:
        sb = create(NEW_REF, md)
        first_info = sb_info(sb.sandbox_id)
        rec["first_sc"] = first_info.get("storageConfig")
        content = f"b1w-marker-{TAG}"
        run(sb, f"echo {content} > /mnt/marker.txt && sync && sha256sum /mnt/marker.txt")
        rec["sha_before"] = run(sb, "sha256sum /mnt/marker.txt")
        t_kill = time.time(); kill(sb); sb = None
        wait, sb2, errs = wait_recreate(NEW_REF, md)
        rec["recreate_wait_s"] = wait; rec["errors_before_ready"] = len(errs); rec["err_samples"] = errs[:2]
        if sb2 is not None:
            rec["second_sc"] = sb_info(sb2.sandbox_id)["storageConfig"]
            rec["marker_after"] = run(sb2, "cat /mnt/marker.txt 2>/dev/null || echo MISSING")
            rec["sha_after"] = run(sb2, "sha256sum /mnt/marker.txt 2>/dev/null || echo MISSING")
            rec["same_storage_id"] = (rec["first_sc"] or {}).get("agentStorageMounts", [{}])[0].get("agentStorageID") == \
                                     (rec["second_sc"] or {}).get("agentStorageMounts", [{}])[0].get("agentStorageID")
    except Exception as e:
        rec["err"] = f"{type(e).__name__}: {str(e)[:400]}"
    finally:
        if sb is not None: kill(sb)
        if sb2 is not None: kill(sb2)
    print(json.dumps(rec, ensure_ascii=False)[:900], flush=True)
    R["B1"] = rec; save()


def test_release_latency():
    print("\n=== release latency (create->kill->available) ===", flush=True)
    key = f"p0-rel-{TAG}"; md = {META_KEY: key}
    rec = {"key": key}; sb = None; sb2 = None
    try:
        sb = create(NEW_REF, md)
        kill(sb); sb = None
        wait, sb2, errs = wait_recreate(NEW_REF, md)
        rec["wait_s"] = wait; rec["errs"] = len(errs); rec["err_sample"] = errs[:1]
    except Exception as e:
        rec["err"] = f"{type(e).__name__}: {str(e)[:300]}"
    finally:
        if sb is not None: kill(sb)
        if sb2 is not None: kill(sb2)
    print(json.dumps(rec, ensure_ascii=False), flush=True)
    R["release_latency"] = rec; save()


def start_build(prefix):
    """建新测试模板并 StartTemplateBuild；返回 (tid,bid,state,detail)。"""
    st, tpl = raw("POST", "/v3/templates", {"name": f"evs-{prefix.lower()}-1222",
                                            "description": f"P0 {prefix} 测试",
                                            "gatewayID": "839fab2a-1909-4527-92df-53bb6fbf2404",
                                            "cpuCount": 2, "memoryMB": 4096,
                                            "labels": {"purpose": "p0-evs-test"}})
    if st not in (200, 201, 202) or not isinstance(tpl, dict) or not tpl.get("templateID"):
        return None, None, f"create_http_{st}", str(tpl)[:300]
    tid, bid = tpl["templateID"], tpl["buildID"]
    body = {"fromImage": IMAGE, "networkConfiguration": NETWORK,
            "invoke": {"protocol": "HTTP", "port": 49983},
            "agencies": {"runtimeAgency": "DefaultAgentArtsRuntimeAgency"},
            "livenessProbe": {"probeHandler": {"httpGet": {"path": "/health", "protocol": "HTTP", "port": 49983}},
                              "probeConfig": {"enabled": True}},
            "storageConfig": STORAGE[prefix]}
    st2, r2 = raw("POST", f"/v2/templates/{tid}/builds/{bid}", body)
    return tid, bid, st2, r2


def poll_build(tid, bid, budget=480):
    t0 = time.time(); last = None
    while time.time() - t0 < budget:
        st, s = raw("GET", f"/templates/{tid}/builds/{bid}/status")
        if isinstance(s, dict):
            cur = s.get("status")
            if cur != last:
                print(f"    [{tid[:8]}/{bid[:8]}] {time.time()-t0:.0f}s status={cur}", flush=True)
                last = cur
            if cur in ("ready", "error"):
                return cur, s.get("reason")
        time.sleep(5)
    return "timeout", None


STORAGE = {
    "a1": {"agentStorageMounts": [{"storageTemplateName": "10datastorge", "readOnly": False, "reuseKey": "a1key"}]},
    "a7": {"agentStorageMounts": [
        {"storageTemplateName": "10datastorge", "mountDir": "/mnt", "readOnly": False, "reuseKey": "a7key1"},
        {"storageTemplateName": "10datastorge", "mountDir": "/data", "readOnly": False, "reuseKey": "a7key2"},
    ]},
}


def test_a1():
    print("\n=== A1 default mountDir (omitted) ===", flush=True)
    tid, bid, st, r = start_build("a1")
    rec = {"templateID": tid, "buildID": bid, "start_http": st, "start_resp": r if st in (200, 201, 202, 204) else str(r)[:500]}
    print("  start:", st, str(r)[:300], flush=True)
    sb = None
    try:
        if st in (200, 201, 202, 204):
            status, reason = poll_build(tid, bid)
            rec["build_status"] = status
            if reason: rec["reason"] = reason
            if status == "ready":
                ref = f"{tid}:{bid}"
                try:
                    sb = create(ref, {"a1key": f"p0-a1-{TAG}"})
                    rec["create_ok"] = True
                    rec["sandbox"] = sb_info(sb.sandbox_id)
                    rec["lsblk"] = run(sb, "lsblk -nr -o NAME,SIZE,MOUNTPOINT | grep -E 'vdc|vdd' || echo NO_VDC")
                    rec["workspace_findmnt"] = run(sb, "findmnt -n /workspace 2>/dev/null || echo NO_WORKSPACE_MNT")
                    rec["workspace_ls"] = run(sb, "ls -ld /workspace 2>/dev/null || echo NO_WORKSPACE_DIR")
                    rec["mnt_findmnt"] = run(sb, "findmnt -n /mnt 2>/dev/null || echo NO_MNT_MNT")
                    rec["df_workspace"] = run(sb, "df -hT /workspace 2>&1 | tail -1")
                    rec["df_mnt"] = run(sb, "df -hT /mnt 2>&1 | tail -1")
                except Exception as e:
                    rec["create_err"] = f"{type(e).__name__}: {str(e)[:400]}"
    finally:
        if sb is not None: kill(sb)
    print(json.dumps(rec, ensure_ascii=False)[:1200], flush=True)
    R["A1"] = rec; save()


def test_a7():
    print("\n=== A7 two mounts in one template ===", flush=True)
    tid, bid, st, r = start_build("a7")
    rec = {"templateID": tid, "buildID": bid, "start_http": st, "start_resp": r if st in (200, 201, 202, 204) else str(r)[:500]}
    print("  start:", st, str(r)[:400], flush=True)
    sb = None
    try:
        if st in (200, 201, 202, 204):
            status, reason = poll_build(tid, bid)
            rec["build_status"] = status
            if reason: rec["reason"] = str(reason)[:500]
            if status == "ready":
                try:
                    sb = create(f"{tid}:{bid}", {"a7key1": f"p0-a7a-{TAG}", "a7key2": f"p0-a7b-{TAG}"})
                    rec["create_ok"] = True
                    rec["sandbox_sc"] = sb_info(sb.sandbox_id)["storageConfig"]
                    rec["lsblk"] = run(sb, "lsblk -nr -o NAME,SIZE,MOUNTPOINT | grep -E '/mnt|/data|vdc|vdd' || echo NONE")
                except Exception as e:
                    rec["create_err"] = f"{type(e).__name__}: {str(e)[:400]}"
    finally:
        if sb is not None: kill(sb)
    print(json.dumps(rec, ensure_ascii=False)[:1200], flush=True)
    R["A7"] = rec; save()


def test_a9():
    print("\n=== A9 naming boundary (reuse_key values) ===", flush=True)
    cases = [
        ("normal", f"p0-a9-{TAG}"),
        ("uppercase", "P0A9ABC"),
        ("slash", "p0/a9slash"),
        ("dotdot", "../escape"),
        ("space", "p0 a9 space"),
        ("chinese", "测试卷"),
        ("len107", "a" * 107),
        ("len108", "a" * 108),
        ("empty", ""),
    ]
    out = []
    for tag, val in cases:
        sb = None; rec = {"case": tag, "value_len": len(val), "preview": (val[:30] + "...") if len(val) > 30 else val}
        md = {META_KEY: val}
        try:
            sb = create(NEW_REF, md, timeout=120)
            rec["ok"] = True
            sc = sb_info(sb.sandbox_id)["storageConfig"]
            rec["storageConfig"] = sc
            m = (sc or {}).get("agentStorageMounts") or [{}]
            rec["derived_name"] = m[0].get("name")
            rec["name_len"] = len(m[0].get("name") or "")
            rec["disk"] = run(sb, "lsblk -nr -o NAME,SIZE,MOUNTPOINT | grep vdc || echo NO_VDC")
        except Exception as e:
            rec["ok"] = False
            rec["error"] = f"{type(e).__name__}: {str(e)[:350]}"
        finally:
            if sb is not None: kill(sb)
        out.append(rec)
        print(json.dumps(rec, ensure_ascii=False)[:400], flush=True)
    R["A9"] = out; save()


if __name__ == "__main__":
    raw_what = sys.argv[1] if len(sys.argv) > 1 else "all"
    whats = {"b1wait", "rel", "a9", "a1", "a7"} if raw_what == "all" else {w.strip() for w in raw_what.split(",")}
    if "b1wait" in whats: test_b1_wait()
    if "rel" in whats: test_release_latency()
    if "a9" in whats: test_a9()
    if "a1" in whats: test_a1()
    if "a7" in whats: test_a7()
    save(); print("SAVED", OUT)
