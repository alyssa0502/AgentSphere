# -*- coding: utf-8 -*-
"""P1-B：A2 mountDir 边界 / A8 规格边界(受阻记录) / C5 TTL 到期+保留策略复用 / E3 挂载点安全。"""
import json, os, sys, time, urllib.request, urllib.error
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.environ["E2B_API_URL"] = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
os.environ["E2B_SANDBOX_URL"] = "https://agent-gateway-xzh-haztsztbmi.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
from e2b import Sandbox
BASE = os.environ["E2B_API_URL"]; KEY = os.environ["E2B_API_KEY"]
SINGLE_TPL = "50f792a8-08ae-404f-b287-1b3b126c258d"
NEW_REF = SINGLE_TPL + ":6b1325e6-0a35-41c1-bd1e-d5fb43c3d48d"
META_KEY = "issues-single-1221"
IMAGE = "swr.cn-north-4.myhuaweicloud.com/whh-poc/swerebench/sweb.eval.x86_64.hynek_1776_structlog-478:latest"
NETWORK = {"networkMode": "private", "targetProjectId": "30665b96249948a093c482fccac01fd8",
           "targetVpcId": "f3378f57-83d8-4234-b22d-4ade0019ac9e",
           "targetSubnetId": "671f3a6f-06c8-445a-830c-05bf632c87a1",
           "targetSecurityGroupIds": ["24a821a4-6729-4096-a504-aeba43435e23"]}
TAG = time.strftime("%m%d%H%M%S")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "p1_results_b_1222.json")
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


def info(sid):
    st, g = raw("GET", f"/sandboxes/{sid}")
    if isinstance(g, dict):
        return {"state": g.get("state"), "metadata": g.get("metadata"), "storageConfig": g.get("storageConfig")}
    return {"http": st, "body": str(g)[:200]}


def run(sb, cmd, t=30):
    try:
        r = sb.commands.run(cmd, user="root", cwd="/root", timeout=t)
        return r.stdout.strip()
    except Exception as e:
        return f"<ERR {type(e).__name__}: {str(e)[:200]}>"


def kill(sb):
    try: sb.kill(); return True
    except Exception as e: return f"err {e}"


def save():
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(R, f, ensure_ascii=False, indent=2)


def create(ref, md, timeout=300):
    return Sandbox.create(template=ref, timeout=timeout, metadata=md)


def wait_recreate(ref, md, max_wait=40, step=1.0):
    t0 = time.time(); errs = []
    while time.time() - t0 < max_wait:
        try: return round(time.time() - t0, 2), create(ref, md, timeout=300), errs
        except Exception as e: errs.append(str(e)[:150]); time.sleep(step)
    return None, None, errs


# ---------- A2 mountDir 边界 ----------
def test_a2():
    print("\n=== A2 mountDir boundaries ===", flush=True)
    tpl_name = "evs-p1mnt-1222"
    tries = [
        ("/root/x", "invalid_root"), ("/etc/x", "invalid_etc"), ("/mnt/../etc", "dotdot"),
        ("mnt", "relative"), ("/aio/x", "outside_allowed"), ("", "empty"),
        ("/tmp/p1dir", "tmp_legal"), ("/data", "data_legal"),
    ]
    out = []
    legal = []
    tid_holder = {}
    for md, tag in tries:
        st, tpl = raw("POST", "/v3/templates", {"name": tpl_name, "description": "P1 A2 mountDir 边界测试",
                                                "gatewayID": "839fab2a-1909-4527-92df-53bb6fbf2404",
                                                "cpuCount": 2, "memoryMB": 4096,
                                                "labels": {"purpose": "p1-evs-test"}})
        if st not in (200, 201, 202):
            out.append({"tag": tag, "mountDir": md, "create_http": st, "resp": str(tpl)[:200]}); continue
        tid, bid = tpl["templateID"], tpl["buildID"]; tid_holder["tid"] = tid
        body = {"fromImage": IMAGE, "networkConfiguration": NETWORK,
                "invoke": {"protocol": "HTTP", "port": 49983},
                "agencies": {"runtimeAgency": "DefaultAgentArtsRuntimeAgency"},
                "livenessProbe": {"probeHandler": {"httpGet": {"path": "/health", "protocol": "HTTP", "port": 49983}},
                                  "probeConfig": {"enabled": True}},
                "storageConfig": {"agentStorageMounts": [{"storageTemplateName": "10datastorge",
                                                          "mountDir": md, "readOnly": False, "reuseKey": "p1mnt"}]}}
        st2, r2 = raw("POST", f"/v2/templates/{tid}/builds/{bid}", body)
        rec = {"tag": tag, "mountDir": md, "start_http": st2, "buildID": bid,
               "resp": r2 if st2 not in (200, 201, 202, 204) else "accepted"}
        out.append(rec)
        print(f"  {tag:16s} mountDir={md!r:15s} -> HTTP {st2} {str(r2)[:180]}", flush=True)
        if st2 in (200, 201, 202, 204):
            legal.append((tag, md, tid, bid))
    R["A2"] = {"templateID": tid_holder.get("tid"), "attempts": out, "accepted": [x[0] for x in legal]}

    # wait accepted builds (may fail if storage config invalid later)
    for tag, md, tid, bid in legal:
        t0 = time.time(); status = None
        while time.time() - t0 < 420:
            st, s = raw("GET", f"/templates/{tid}/builds/{bid}/status")
            if isinstance(s, dict):
                status = s.get("status")
                if status in ("ready", "error"):
                    break
            time.sleep(5)
        rec_e = {"tag": tag, "mountDir": md, "build_status": status, "wait_s": round(time.time() - t0, 1)}
        if status == "ready":
            sb = None
            try:
                sb = create(f"{tid}:{bid}", {"p1mnt": f"p1-a2-{tag}-{TAG}"}, timeout=180)
                rec_e["create_ok"] = True
                rec_e["sc"] = info(sb.sandbox_id).get("storageConfig")
                rec_e["lsblk"] = run(sb, "lsblk -nr -o NAME,SIZE,MOUNTPOINT | grep vdc || echo NO_VDC")
                rec_e["df_mount"] = run(sb, f"df -hT {md} 2>&1 | tail -1")
                rec_e["workspace_ls"] = run(sb, "ls -ld /workspace 2>/dev/null || echo NO_WORKSPACE")
                rec_e["etc_check"] = run(sb, "ls -ld /etc/x 2>/dev/null || echo NO_ETC_X")
            except Exception as e:
                rec_e["err"] = f"{type(e).__name__}: {str(e)[:300]}"
            finally:
                if sb is not None: kill(sb)
        out.append(rec_e)
        print("  accepted result:", json.dumps(rec_e, ensure_ascii=False)[:500], flush=True)
    R["A2"] = {"templateID": tid_holder.get("tid"), "attempts": out}
    save()


# ---------- A8 规格边界（受阻） ----------
def test_a8():
    print("\n=== A8 size boundaries (blocked) ===", flush=True)
    st, d = raw("GET", "/v2/templates?limit=100")
    R["A8"] = {"status": "blocked",
               "reason": "公开 API 无创建/查询存储模板接口；当前唯一存储模板 10datastorge 规格固定 10GiB（实测 df 9.7G），无法构造 1GiB/32GiB/越界规格",
               "existing_size_check": "10datastorge → lsblk vdc 10G / df 9.7G ext4"}
    print(json.dumps(R["A8"], ensure_ascii=False), flush=True)
    save()


# ---------- C5 TTL 到期 + 保留策略复用 ----------
def test_c5():
    print("\n=== C5 TTL expiry + retain policy ===", flush=True)
    k = f"p0-c5-{TAG}"; md = {META_KEY: k}; sb = sb2 = None; rec = {"key": k}
    try:
        t0 = time.time()
        sb = create(NEW_REF, md, timeout=60)
        sid = sb.sandbox_id
        rec["sid"] = sid
        run(sb, f"echo ttl-marker-{TAG} > /mnt/ttl.txt && sync && sha256sum /mnt/ttl.txt")
        rec["sha_before"] = run(sb, "sha256sum /mnt/ttl.txt")
        # 轮询直到沙箱被平台回收（GET 404 或 state 变化）
        gone_at = None; last_state = None; states = []
        while time.time() - t0 < 180:
            st, g = raw("GET", f"/sandboxes/{sid}")
            if st == 404:
                gone_at = round(time.time() - t0, 1); break
            if isinstance(g, dict):
                s = g.get("state")
                if s != last_state:
                    states.append((round(time.time() - t0, 1), s)); last_state = s
            time.sleep(3)
        rec["gone_after_s"] = gone_at; rec["states"] = states
        print("  gone_after_s=", gone_at, "states=", states, flush=True)
        # 同 key 重建（等待 available）
        wait, sb2, errs = wait_recreate(NEW_REF, md, max_wait=40)
        rec["recreate_wait_s"] = wait; rec["errs"] = len(errs); rec["err_sample"] = errs[:2]
        if sb2 is not None:
            rec["sc2"] = info(sb2.sandbox_id).get("storageConfig")
            rec["marker_after"] = run(sb2, "cat /mnt/ttl.txt 2>/dev/null || echo MISSING")
            rec["sha_after"] = run(sb2, "sha256sum /mnt/ttl.txt 2>/dev/null || echo MISSING")
    except Exception as e:
        rec["err"] = f"{type(e).__name__}: {str(e)[:400]}"
    finally:
        if sb is not None:
            try: kill(sb)
            except Exception: pass
        if sb2 is not None: kill(sb2)
    print(json.dumps(rec, ensure_ascii=False)[:800], flush=True)
    R["C5"] = rec; save()


# ---------- E3 挂载点安全 ----------
def test_e3():
    print("\n=== E3 mount point safety ===", flush=True)
    k = f"p0-e3-{TAG}"; sb = None; rec = {"key": k}
    try:
        sb = create(NEW_REF, {META_KEY: k}, timeout=180)
        rec["mounts"] = run(sb, "findmnt -n -o TARGET,SOURCE,FSTYPE | grep -E '/mnt|/workspace|vdc' || echo NONE")
        rec["workspace"] = run(sb, "ls -ld /workspace 2>/dev/null || echo NO_WORKSPACE")
        rec["system_dirs"] = run(sb, "ls -ld /etc /bin /usr /root | head -6; stat -c '%U %G %a' /mnt /etc /root")
        rec["umount_try"] = run(sb, "umount /mnt 2>&1; echo EXIT=$?; ls /mnt >/dev/null 2>&1 && echo STILL_ACCESSIBLE || echo INACCESSIBLE")
        rec["remount_check"] = run(sb, "findmnt -n /mnt >/dev/null && echo MOUNTED || echo NOT_MOUNTED")
    except Exception as e:
        rec["err"] = f"{type(e).__name__}: {str(e)[:300]}"
    finally:
        if sb is not None: kill(sb)
    print(json.dumps(rec, ensure_ascii=False)[:900], flush=True)
    R["E3"] = rec; save()


if __name__ == "__main__":
    whats = set((sys.argv[1] if len(sys.argv) > 1 else "all").split(","))
    if "all" in whats: whats = {"a2", "a8", "c5", "e3"}
    if "a2" in whats: test_a2()
    if "a8" in whats: test_a8()
    if "c5" in whats: test_c5()
    if "e3" in whats: test_e3()
    save(); print("SAVED", OUT)
