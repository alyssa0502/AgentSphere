# -*- coding: utf-8 -*-
"""P0 测试：B1 保留复用 / B4 同 key 单实例 / B5 kill→立即重建 / C1 pause→resume / C3 resume 换盘 / A6 新旧 build 继承。"""
import hashlib, json, os, sys, time, urllib.request, urllib.error

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
KEY = os.environ["E2B_API_KEY"]
GW = "https://agent-gateway-xzh-haztsztbmi.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
os.environ["E2B_API_URL"] = BASE
os.environ["E2B_SANDBOX_URL"] = GW
from e2b import Sandbox

SINGLE_TPL = "50f792a8-08ae-404f-b287-1b3b126c258d"
OLD_REF = SINGLE_TPL + ":ef1f11b8-4e25-4c3d-9bc7-fd403aa1f58a"   # 无盘旧 build
NEW_REF = SINGLE_TPL + ":6b1325e6-0a35-41c1-bd1e-d5fb43c3d48d"   # 带盘新 build
META_KEY = "issues-single-1221"
TAG = time.strftime("%m%d%H%M%S")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "p0_results_1222.json")
R = {}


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
        return {"state": g.get("state"), "metadata": g.get("metadata"),
                "storageConfig": g.get("storageConfig"), "timeout": g.get("timeout")}
    return {"http": st, "body": str(g)[:300]}


def run(sb, cmd, t=20):
    try:
        r = sb.commands.run(cmd, user="root", cwd="/root", timeout=t)
        return r.stdout.strip()
    except Exception as e:
        return f"<ERR {type(e).__name__}: {str(e)[:150]}>"


def disk_view(sb):
    return run(sb, "lsblk -nr -o NAME,SIZE,MOUNTPOINT | grep -E 'vdc|/mnt|/workspace' || echo NO_DISK")


def save():
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(R, f, ensure_ascii=False, indent=2)


def kill(sb):
    try:
        sb.kill()
        return True
    except Exception as e:
        return f"err {type(e).__name__}: {str(e)[:100]}"


def create(ref, md, timeout=300):
    return Sandbox.create(template=ref, timeout=timeout, metadata=md)


# ---------------- B1 保留策略同 key 复用（数据延续） ----------------
def test_b1():
    print("\n=== B1 retain/reuse same key ===", flush=True)
    k = f"p0-b1-{TAG}"
    md = {META_KEY: k}
    res = {"key": k, "steps": []}
    sb1 = None; sb2 = None
    try:
        sb1 = create(NEW_REF, md)
        info1 = sb_info(sb1.sandbox_id)
        content = f"b1-marker-{TAG}"
        run(sb1, f"echo {content} > /mnt/marker.txt && sha256sum /mnt/marker.txt")
        sha1 = run(sb1, "sha256sum /mnt/marker.txt; stat -c %s /mnt/marker.txt")
        res["first"] = {"sid": sb1.sandbox_id, "info": info1, "disk": disk_view(sb1), "sha": sha1}
        print("  first:", json.dumps(res["first"], ensure_ascii=False)[:500], flush=True)
        kr = kill(sb1); sb1 = None
        t0 = time.time()
        try:
            sb2 = create(NEW_REF, md)
            res["recreate_ok"] = True
            res["recreate_s"] = round(time.time() - t0, 3)
            info2 = sb_info(sb2.sandbox_id)
            sha2 = run(sb2, "sha256sum /mnt/marker.txt 2>/dev/null || echo MISSING")
            res["second"] = {"sid": sb2.sandbox_id, "info": info2, "disk": disk_view(sb2), "sha": sha2}
            print("  second:", json.dumps(res["second"], ensure_ascii=False)[:500], flush=True)
        except Exception as e:
            res["recreate_ok"] = False
            res["recreate_err"] = f"{type(e).__name__}: {str(e)[:400]}"
            print("  recreate err:", res["recreate_err"], flush=True)
        res["kill1"] = str(kr)
    except Exception as e:
        res["err"] = f"{type(e).__name__}: {str(e)[:400]}"
        print("  B1 err:", res["err"], flush=True)
    finally:
        if sb1 is not None: kill(sb1)
        if sb2 is not None: kill(sb2)
    R["B1"] = res; save()


# ---------------- B4 同 key 运行中再创建（单实例读写） ----------------
def test_b4():
    print("\n=== B4 same key while running (single-instance) ===", flush=True)
    k = f"p0-b4-{TAG}"
    md = {META_KEY: k}
    res = {"key": k}
    a = None; b = None
    try:
        a = create(NEW_REF, md)
        res["A"] = {"sid": a.sandbox_id, "info": sb_info(a.sandbox_id), "disk": disk_view(a)}
        run(a, "echo fromA > /mnt/owner.txt; sync")
        try:
            b = create(NEW_REF, md, timeout=120)
            res["B_create"] = "OK"
            res["B"] = {"sid": b.sandbox_id, "info": sb_info(b.sandbox_id), "disk": disk_view(b)}
            res["B_sees_A"] = run(b, "cat /mnt/owner.txt 2>/dev/null || echo NO")
            print("  A:", json.dumps(res["A"], ensure_ascii=False)[:300], flush=True)
            print("  B:", json.dumps(res["B"], ensure_ascii=False)[:300], flush=True)
            print("  B sees A file:", res["B_sees_A"], flush=True)
        except Exception as e:
            res["B_create"] = f"REJECTED {type(e).__name__}: {str(e)[:500]}"
            print("  B create rejected:", res["B_create"], flush=True)
    except Exception as e:
        res["err"] = f"{type(e).__name__}: {str(e)[:400]}"
        print("  B4 err:", res["err"], flush=True)
    finally:
        if a is not None: kill(a)
        if b is not None: kill(b)
    R["B4"] = res; save()


# ---------------- B5 kill → 立即同 key 重建（竞态循环） ----------------
def test_b5(rounds=10):
    print("\n=== B5 kill -> immediate recreate race ===", flush=True)
    k = f"p0-b5-{TAG}"
    md = {META_KEY: k}
    loops = []
    for i in range(rounds):
        rec = {"i": i}
        sb = None
        try:
            sb = create(NEW_REF, md, timeout=120)
            info = sb_info(sb.sandbox_id)
            sc = (info.get("storageConfig") or {}).get("agentStorageMounts") or [{}]
            rec["ok_create"] = True
            rec["id"] = sc[0].get("agentStorageID") if sc else None
            rec["name"] = sc[0].get("name") if sc else None
            run(sb, f"echo iter-{i} > /mnt/iter.txt && sync")
            t_kill = time.time()
            kr = kill(sb); sb = None
            rec["kill_ms"] = round((time.time() - t_kill) * 1000, 1)
            t0 = time.time()
            sb = create(NEW_REF, md, timeout=120)
            rec["recreate_s"] = round(time.time() - t0, 3)
            info2 = sb_info(sb.sandbox_id)
            sc2 = (info2.get("storageConfig") or {}).get("agentStorageMounts") or [{}]
            rec["id2"] = sc2[0].get("agentStorageID") if sc2 else None
            rec["name2"] = sc2[0].get("name") if sc2 else None
            rec["file"] = run(sb, "cat /mnt/iter.txt 2>/dev/null || echo MISSING")
            rec["ok_recreate"] = True
        except Exception as e:
            rec["error"] = f"{type(e).__name__}: {str(e)[:400]}"
            rec["ok_recreate"] = rec.get("ok_recreate", False)
        finally:
            if sb is not None: kill(sb)
        loops.append(rec)
        print(f"  round {i}: {json.dumps(rec, ensure_ascii=False)[:300]}", flush=True)
        if "error" in rec and "REJECTED" not in rec.get("error", ""):
            # 出错后同 key 可能进入 error 状态，继续下一轮会连锁失败；仍记录一轮后 break
            pass
    R["B5"] = {"key": k, "rounds": loops}; save()


# ---------------- C1 pause -> resume 盘与数据 ----------------
def test_c1():
    print("\n=== C1 pause -> resume disk/data ===", flush=True)
    k = f"p0-c1-{TAG}"
    md = {META_KEY: k}
    res = {"key": k}
    sb = None; sb2 = None
    try:
        sb = create(NEW_REF, md)
        content = f"c1-marker-{TAG}"
        run(sb, f"echo {content} > /mnt/c1.txt && sync && sha256sum /mnt/c1.txt")
        res["before"] = {"sid": sb.sandbox_id, "info": sb_info(sb.sandbox_id),
                         "disk": disk_view(sb), "sha": run(sb, "sha256sum /mnt/c1.txt")}
        p0 = time.time()
        sb.pause()
        res["pause_s"] = round(time.time() - p0, 3)
        res["after_pause_info"] = sb_info(sb.sandbox_id)
        c0 = time.time()
        sb2 = Sandbox.connect(sb.sandbox_id)
        res["connect_s"] = round(time.time() - c0, 3)
        res["after"] = {"info": sb_info(sb.sandbox_id), "disk": disk_view(sb2),
                        "sha": run(sb2, "sha256sum /mnt/c1.txt 2>/dev/null || echo MISSING")}
        res["write_after"] = run(sb2, "echo after-resume >> /mnt/c1.txt && wc -l /mnt/c1.txt")
        print("  before:", json.dumps(res["before"], ensure_ascii=False)[:400], flush=True)
        print("  after :", json.dumps(res["after"], ensure_ascii=False)[:400], flush=True)
    except Exception as e:
        res["err"] = f"{type(e).__name__}: {str(e)[:400]}"
        print("  C1 err:", res["err"], flush=True)
    finally:
        if sb2 is not None: kill(sb2)
        elif sb is not None: kill(sb)
    R["C1"] = res; save()


# ---------------- C3 resume 时尝试换盘 ----------------
def test_c3():
    print("\n=== C3 try to swap disk on resume ===", flush=True)
    k = f"p0-c3-{TAG}"
    md = {META_KEY: k}
    res = {"key": k}
    sb = None; sb2 = None
    try:
        sb = create(NEW_REF, md)
        run(sb, f"echo c3-orig-{TAG} > /mnt/c3.txt && sync")
        res["before"] = {"sid": sb.sandbox_id, "info": sb_info(sb.sandbox_id), "disk": disk_view(sb)}
        sb.pause()
        # 带“换盘”字段的 raw connect
        st, r = raw("POST", f"/sandboxes/{sb.sandbox_id}/connect", {
            "timeout": 300,
            "metadata": {META_KEY: f"{k}-swapped"},
            "storageConfig": {"agentStorageMounts": [{"storageTemplateName": "10datastorge",
                                                      "mountDir": "/data", "readOnly": False,
                                                      "reuseKey": META_KEY}]},
        })
        res["raw_connect"] = {"http": st, "resp": r if not isinstance(r, dict) else {kk: r[kk] for kk in list(r)[:6]}}
        print("  raw connect with swap fields:", st, str(r)[:300], flush=True)
        # 确认状态
        res["after_connect_info"] = sb_info(sb.sandbox_id)
        try:
            sb2 = Sandbox.connect(sb.sandbox_id)
            res["after_disk"] = disk_view(sb2)
            res["marker"] = run(sb2, "cat /mnt/c3.txt 2>/dev/null || echo MISSING")
            res["data_dir"] = run(sb2, "ls -ld /data 2>/dev/null; ls /data 2>/dev/null | head -3; findmnt -n /data 2>/dev/null || echo NO_DATA_MNT")
        except Exception as e:
            res["connect2_err"] = f"{type(e).__name__}: {str(e)[:300]}"
            print("  connect2 err:", res["connect2_err"], flush=True)
    except Exception as e:
        res["err"] = f"{type(e).__name__}: {str(e)[:400]}"
        print("  C3 err:", res["err"], flush=True)
    finally:
        if sb2 is not None: kill(sb2)
        elif sb is not None: kill(sb)
    R["C3"] = res; save()


# ---------------- A6 新旧 build 存储继承 ----------------
def test_a6():
    print("\n=== A6 old/new build storage inheritance ===", flush=True)
    res = {}
    cases = [
        ("old_build_no_metadata", OLD_REF, {}),
        ("old_build_with_metadata", OLD_REF, {META_KEY: f"p0-a6-old-{TAG}"}),
        ("new_build_no_metadata", NEW_REF, {}),
        ("new_build_with_metadata", NEW_REF, {META_KEY: f"p0-a6-new-{TAG}"}),
        ("template_only_with_metadata", SINGLE_TPL, {META_KEY: f"p0-a6-tpl-{TAG}"}),
    ]
    for name, ref, md in cases:
        sb = None; rec = {"ref": ref, "md": md}
        try:
            sb = create(ref, md, timeout=120)
            rec["ok"] = True
            rec["info"] = sb_info(sb.sandbox_id)
            rec["disk"] = disk_view(sb)
        except Exception as e:
            rec["ok"] = False
            rec["error"] = f"{type(e).__name__}: {str(e)[:400]}"
        finally:
            if sb is not None: kill(sb)
        res[name] = rec
        print(f"  {name}: ok={rec['ok']} disk={rec.get('disk')} err={rec.get('error','')[:160]}", flush=True)
        print(f"      sc={json.dumps((rec.get('info') or {}).get('storageConfig'), ensure_ascii=False)[:200]}", flush=True)
    R["A6"] = res; save()


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    tests = {"B1": test_b1, "B4": test_b4, "B5": test_b5, "C1": test_c1, "C3": test_c3, "A6": test_a6}
    if which == "all":
        for fn in tests.values(): fn()
    else:
        for w in which.split(","):
            tests[w.strip()]()
    save()
    print("\nSAVED", OUT)
