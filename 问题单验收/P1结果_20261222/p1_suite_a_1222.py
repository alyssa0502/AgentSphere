# -*- coding: utf-8 -*-
"""P1-A：A3 非root访问 / A4 metadata校验 / B3+E2 不同key隔离 / B6 跨模板复用 / B8 error盘永久性 / B9 100MB数据一致性 / C4 pause抢占 / C7 反复pause-resume / E1 写满盘。"""
import json, os, sys, time, urllib.request, urllib.error
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.environ["E2B_API_URL"] = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
os.environ["E2B_SANDBOX_URL"] = "https://agent-gateway-xzh-haztsztbmi.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
from e2b import Sandbox
BASE = os.environ["E2B_API_URL"]; KEY = os.environ["E2B_API_KEY"]
SINGLE_TPL = "50f792a8-08ae-404f-b287-1b3b126c258d"
NEW_REF = SINGLE_TPL + ":6b1325e6-0a35-41c1-bd1e-d5fb43c3d48d"
MULTI_EVS_REF = "bb04c4bd-bd2b-4ca5-9c9e-d025fd06e5f9:98e896b1-ae7b-4d08-8b99-84d60dea656a"
META_KEY = "issues-single-1221"
MULTI_KEY = "issues-accept-1221"
TAG = time.strftime("%m%d%H%M%S")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "p1_results_a_1222.json")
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


def run(sb, cmd, t=30, user="root", cwd="/root"):
    try:
        r = sb.commands.run(cmd, user=user, cwd=cwd, timeout=t)
        return {"exit": r.exit_code, "out": r.stdout.strip()[:1500], "err": r.stderr.strip()[:500]}
    except Exception as e:
        return {"err": f"{type(e).__name__}: {str(e)[:300]}"}


def kill(sb):
    try: sb.kill(); return True
    except Exception as e: return f"err {e}"


def save():
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(R, f, ensure_ascii=False, indent=2)


def create(ref, md, timeout=300):
    return Sandbox.create(template=ref, timeout=timeout, metadata=md)


def wait_recreate(ref, md, max_wait=30, step=1.0):
    t0 = time.time(); errs = []
    while time.time() - t0 < max_wait:
        try: return round(time.time() - t0, 2), create(ref, md), errs
        except Exception as e: errs.append(str(e)[:150]); time.sleep(step)
    return None, None, errs


def sc_id(sb):
    sc = info(sb.sandbox_id).get("storageConfig") or {}
    m = sc.get("agentStorageMounts") or [{}]
    return m[0]


# ---------- A4 metadata 校验 ----------
def test_a4():
    print("\n=== A4 metadata/reuse_key validation ===", flush=True)
    cases = [
        ("no_metadata_param", None),
        ("empty_dict", {}),
        ("missing_key", {"other": "x"}),
        ("single_char", {META_KEY: "1"}),
        ("trailing_hyphen", {META_KEY: "abc-"}),
        ("leading_hyphen", {META_KEY: "-abc"}),
        ("underscore", {META_KEY: "a_b"}),
        ("len128", {META_KEY: "a" * 128}),
        ("len4096", {META_KEY: "a" * 4096}),
        ("multi_keys", {META_KEY: f"p0-a4-{TAG}", "extra": "v"}),
    ]
    out = []
    for name, md in cases:
        sb = None; rec = {"case": name, "value_len": (len(list(md.values())[0]) if md and isinstance(list(md.values())[0], str) else None)}
        try:
            sb = create(NEW_REF, md, timeout=120)
            rec["ok"] = True
            rec["sc"] = info(sb.sandbox_id).get("storageConfig")
            rec["disk"] = run(sb, "lsblk -nr -o NAME,SIZE,MOUNTPOINT | grep vdc || echo NO_VDC")["out"]
        except Exception as e:
            rec["ok"] = False; rec["error"] = f"{type(e).__name__}: {str(e)[:400]}"
        finally:
            if sb is not None: kill(sb)
        out.append(rec)
        print(f"  {name}: ok={rec['ok']} {rec.get('error','')[:160]}", flush=True)
    R["A4"] = out; save()


# ---------- A3 非 root 访问 ----------
def test_a3():
    print("\n=== A3 root/non-root access ===", flush=True)
    k = f"p0-a3-{TAG}"; sb = None; rec = {"key": k}
    try:
        sb = create(NEW_REF, {META_KEY: k})
        rec["mount_owner"] = run(sb, "stat -c '%U %G %a' /mnt; findmnt -n /mnt | head -1")
        rec["nobody_ls"] = run(sb, "su -s /bin/sh nobody -c 'ls -ld /mnt; echo test > /mnt/nobody.txt' 2>&1; echo EXIT=$?")
        rec["nobody_run"] = run(sb, "id; echo hi", user="nobody", cwd="/tmp")
        rec["root_write"] = run(sb, "touch /mnt/root.txt && echo root-ok")
    except Exception as e:
        rec["err"] = f"{type(e).__name__}: {str(e)[:300]}"
    finally:
        if sb is not None: kill(sb)
    print(json.dumps(rec, ensure_ascii=False)[:800], flush=True)
    R["A3"] = rec; save()


# ---------- B3 + E2 不同 key 隔离 ----------
def test_b3_e2():
    print("\n=== B3/E2 different keys isolation ===", flush=True)
    k1, k2 = f"p0-b3a-{TAG}", f"p0-b3b-{TAG}"
    a = b = None; rec = {"k1": k1, "k2": k2}
    try:
        a = create(NEW_REF, {META_KEY: k1}); b = create(NEW_REF, {META_KEY: k2})
        rec["a_sc"] = sc_id(a); rec["b_sc"] = sc_id(b)
        run(a, f"echo a-secret-{TAG} > /mnt/secret.txt")
        run(b, f"echo b-secret-{TAG} > /mnt/secret.txt")
        rec["a_reads_b"] = run(a, "cat /mnt/secret.txt")["out"]
        rec["b_reads_a"] = run(b, "cat /mnt/secret.txt")["out"]
        rec["a_ls"] = run(a, "ls /mnt")["out"]; rec["b_ls"] = run(b, "ls /mnt")["out"]
    except Exception as e:
        rec["err"] = f"{type(e).__name__}: {str(e)[:300]}"
    finally:
        if a is not None: kill(a)
        if b is not None: kill(b)
    print(json.dumps(rec, ensure_ascii=False)[:600], flush=True)
    R["B3_E2"] = rec; save()


# ---------- B6 保留盘跨模板复用 ----------
def test_b6():
    print("\n=== B6 retained disk across sandbox templates ===", flush=True)
    k = f"p0-b6-{TAG}"; a = b = None; rec = {"value": k}
    try:
        a = create(NEW_REF, {META_KEY: k}, timeout=180)
        sc1 = sc_id(a)
        rec["first_sc"] = sc1
        rec["write"] = run(a, f"echo cross-template-{TAG} > /mnt/cross.txt; sha256sum /mnt/cross.txt")
        kill(a); a = None
        time.sleep(2.5)
        try:
            b = create(MULTI_EVS_REF, {MULTI_KEY: k}, timeout=180)
            rec["second_ok"] = True
            rec["second_sc"] = sc_id(b)
            rec["second_read"] = run(b, "cat /mnt/cross.txt 2>/dev/null || echo MISSING")
            rec["same_storage_id"] = (sc1.get("agentStorageID") == sc_id(b).get("agentStorageID"))
        except Exception as e:
            rec["second_ok"] = False; rec["second_error"] = f"{type(e).__name__}: {str(e)[:400]}"
    except Exception as e:
        rec["err"] = f"{type(e).__name__}: {str(e)[:400]}"
    finally:
        if a is not None: kill(a)
        if b is not None: kill(b)
    print(json.dumps(rec, ensure_ascii=False)[:900], flush=True)
    R["B6"] = rec; save()


# ---------- B8 error 盘是否自动恢复 ----------
def test_b8():
    print("\n=== B8 error disk permanence ===", flush=True)
    rec = {}
    sb = None
    try:
        # E1 失败批的 key: multi template reuseKey issues-accept-1221, value volley-30
        sb = create(MULTI_EVS_REF, {MULTI_KEY: "volley-30"}, timeout=120)
        rec["ok"] = True; rec["sc"] = sc_id(sb)
    except Exception as e:
        rec["ok"] = False; rec["error"] = f"{type(e).__name__}: {str(e)[:500]}"
    finally:
        if sb is not None: kill(sb)
    print(json.dumps(rec, ensure_ascii=False)[:500], flush=True)
    R["B8"] = rec; save()


# ---------- B9 100MB 数据一致性 ----------
def test_b9():
    print("\n=== B9 100MB data consistency ===", flush=True)
    k = f"p0-b9-{TAG}"; sb = sb2 = None; rec = {"key": k}
    try:
        sb = create(NEW_REF, {META_KEY: k}, timeout=300)
        r = run(sb, "yes ABCDEFGHIJKLMNOP | head -c 104857600 > /mnt/big.bin; sync; sha256sum /mnt/big.bin; stat -c %s /mnt/big.bin", t=120)
        rec["write"] = r
        rec["before_sha"] = r.get("out", "")
        kill(sb); sb = None
        wait, sb2, errs = wait_recreate(NEW_REF, {META_KEY: k}, max_wait=30)
        rec["recreate_wait_s"] = wait; rec["errs"] = len(errs)
        if sb2 is not None:
            r2 = run(sb2, "sha256sum /mnt/big.bin 2>/dev/null || echo MISSING; stat -c %s /mnt/big.bin 2>/dev/null", t=120)
            rec["after"] = r2
            rec["same_id"] = (sc_id(sb2).get("agentStorageID"))
    except Exception as e:
        rec["err"] = f"{type(e).__name__}: {str(e)[:400]}"
    finally:
        if sb is not None: kill(sb)
        if sb2 is not None: kill(sb2)
    print(json.dumps(rec, ensure_ascii=False)[:900], flush=True)
    R["B9"] = rec; save()


# ---------- C4 pause 期间同 key 抢占 ----------
def test_c4():
    print("\n=== C4 create same key while paused ===", flush=True)
    k = f"p0-c4-{TAG}"; a = b = None; rec = {"key": k}
    try:
        a = create(NEW_REF, {META_KEY: k}, timeout=300)
        run(a, "echo paused-data > /mnt/c4.txt; sync")
        a.pause()
        rec["state_after_pause"] = info(a.sandbox_id).get("state")
        try:
            b = create(NEW_REF, {META_KEY: k}, timeout=120)
            rec["second_create"] = "OK"
            rec["b_sc"] = sc_id(b)
            rec["b_can_read"] = run(b, "cat /mnt/c4.txt 2>/dev/null || echo MISSING")
        except Exception as e:
            rec["second_create"] = f"REJECTED {type(e).__name__}: {str(e)[:400]}"
        a2 = Sandbox.connect(a.sandbox_id)
        rec["a_still_read"] = run(a2, "cat /mnt/c4.txt")
        kill(a2); a = None
    except Exception as e:
        rec["err"] = f"{type(e).__name__}: {str(e)[:400]}"
    finally:
        if a is not None: kill(a)
        if b is not None: kill(b)
    print(json.dumps(rec, ensure_ascii=False)[:800], flush=True)
    R["C4"] = rec; save()


# ---------- C7 反复 pause/resume 20 次 ----------
def test_c7():
    print("\n=== C7 20x pause/resume ===", flush=True)
    k = f"p0-c7-{TAG}"; sb = None; rec = {"key": k, "rounds": []}
    try:
        sb = create(NEW_REF, {META_KEY: k}, timeout=600)
        sid = sb.sandbox_id; first_id = sc_id(sb).get("agentStorageID")
        rec["first_id"] = first_id
        for i in range(20):
            rr = {"i": i}
            try:
                run(sb, f"echo line-{i} >> /mnt/c7.txt; sync")
                p0 = time.time(); sb.pause(); rr["pause_s"] = round(time.time() - p0, 3)
                c0 = time.time(); sb = Sandbox.connect(sid); rr["connect_s"] = round(time.time() - c0, 3)
                rr["lines"] = run(sb, "wc -l < /mnt/c7.txt")["out"]
                rr["disk"] = run(sb, "lsblk -nr -o NAME,SIZE,MOUNTPOINT | grep vdc || echo NO_VDC")["out"]
                sc = info(sid).get("storageConfig") or {}
                rr["same_id"] = ((sc.get("agentStorageMounts") or [{}])[0].get("agentStorageID") == first_id)
            except Exception as e:
                rr["err"] = f"{type(e).__name__}: {str(e)[:300]}"
                break
            rec["rounds"].append(rr)
        rec["summary"] = {"ok_rounds": sum(1 for r in rec["rounds"] if "err" not in r),
                          "lines_final": rec["rounds"][-1].get("lines") if rec["rounds"] else None,
                          "same_id_all": all(r.get("same_id") for r in rec["rounds"])}
        print("  summary:", rec["summary"], flush=True)
    except Exception as e:
        rec["err"] = f"{type(e).__name__}: {str(e)[:400]}"
    finally:
        if sb is not None: kill(sb)
    R["C7"] = rec; save()


# ---------- E1 写满盘 ----------
def test_e1():
    print("\n=== E1 fill disk / ENOSPC ===", flush=True)
    k = f"p0-e1-{TAG}"; sb = None; rec = {"key": k}
    try:
        sb = create(NEW_REF, {META_KEY: k}, timeout=300)
        rec["sys_before"] = run(sb, "df -h / | tail -1")["out"]
        rec["evs_before"] = run(sb, "df -h /mnt | tail -1")["out"]
        rec["fallocate"] = run(sb, "fallocate -l 11G /mnt/huge 2>&1; echo EXIT=$?")
        rec["evs_after"] = run(sb, "df -h /mnt | tail -1")["out"]
        rec["sys_after"] = run(sb, "df -h / | tail -1")["out"]
        rec["ls_mnt"] = run(sb, "ls -la /mnt | head -5")["out"]
    except Exception as e:
        rec["err"] = f"{type(e).__name__}: {str(e)[:300]}"
    finally:
        if sb is not None: kill(sb)
    print(json.dumps(rec, ensure_ascii=False)[:900], flush=True)
    R["E1"] = rec; save()


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    fns = {"a4": test_a4, "a3": test_a3, "b3": test_b3_e2, "b6": test_b6, "b8": test_b8,
           "b9": test_b9, "c4": test_c4, "c7": test_c7, "e1": test_e1}
    if which == "all":
        for f in fns.values(): f()
    else:
        for w in which.split(","): fns[w.strip()]()
    save(); print("SAVED", OUT)
