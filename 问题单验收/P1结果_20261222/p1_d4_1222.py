# -*- coding: utf-8 -*-
"""P1-D4：50 唯一 reuse_key 并发 create → 写 marker → kill → 立即同 50 key 并发重建 → 等 3s 重试失败者 → 校验数据。"""
import concurrent.futures as cf, json, os, sys, time
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.environ["E2B_API_URL"] = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
os.environ["E2B_SANDBOX_URL"] = "https://agent-gateway-xzh-haztsztbmi.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
from e2b import Sandbox
REF = "50f792a8-08ae-404f-b287-1b3b126c258d:6b1325e6-0a35-41c1-bd1e-d5fb43c3d48d"
MK = "issues-single-1221"
TAG = time.strftime("%m%d%H%M%S")
N = 50
KEYS = [f"p0-d4-{TAG}-{i}" for i in range(N)]
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "p1_d4_results_1222.json")
R = {"tag": TAG, "N": N}


def one_create(i):
    t0 = time.time()
    try:
        sb = Sandbox.create(template=REF, timeout=300, metadata={MK: KEYS[i]})
        return {"i": i, "ok": True, "sid": sb.sandbox_id, "s": round(time.time() - t0, 2)}, sb
    except Exception as e:
        return {"i": i, "ok": False, "error": f"{type(e).__name__}: {str(e)[:300]}", "s": round(time.time() - t0, 2)}, None


def main():
    # phase1 create 50 unique
    t0 = time.time(); sbs = {}; rec1 = []
    with cf.ThreadPoolExecutor(max_workers=50) as ex:
        futs = [ex.submit(one_create, i) for i in range(N)]
        for f in cf.as_completed(futs):
            info, sb = f.result()
            rec1.append(info)
            if sb is not None: sbs[info["i"]] = sb
    R["phase1_create"] = {"ok": sum(1 for x in rec1 if x["ok"]), "elapsed": round(time.time() - t0, 2),
                          "errors": [x for x in rec1 if not x["ok"]][:5]}
    print("phase1 create ok:", R["phase1_create"]["ok"], "/", N, "elapsed", R["phase1_create"]["elapsed"], flush=True)

    # write markers concurrently
    def wr(i, sb):
        try:
            sb.commands.run(f"echo d4-{TAG}-{i} > /mnt/marker.txt && sync", user="root", cwd="/root", timeout=20)
            return True
        except Exception as e:
            return f"err {e}"
    with cf.ThreadPoolExecutor(max_workers=50) as ex:
        wres = list(ex.map(lambda kv: (kv[0], wr(kv[0], kv[1])), sbs.items()))
    R["markers_written"] = sum(1 for _, r in wres if r is True)
    print("markers written:", R["markers_written"], flush=True)

    # kill all
    t_k = time.time()
    with cf.ThreadPoolExecutor(max_workers=50) as ex:
        list(ex.map(lambda sb: (lambda: sb.kill())() if True else None, sbs.values()))
        # fallback
    R["kill_elapsed"] = round(time.time() - t_k, 2)
    print("killed in", R["kill_elapsed"], flush=True)

    # immediate concurrent recreate same keys
    rec2 = []
    with cf.ThreadPoolExecutor(max_workers=50) as ex:
        futs = [ex.submit(one_create, i) for i in range(N)]
        for f in cf.as_completed(futs):
            info, sb = f.result()
            rec2.append(info)
    ok2 = {x["i"] for x in rec2 if x["ok"]}
    fail2 = [x for x in rec2 if not x["ok"]]
    R["phase2_immediate"] = {"ok": len(ok2), "fail": len(fail2),
                             "err_kinds": sorted({x.get("error", "")[:120] for x in fail2})[:5]}
    print("phase2 immediate:", R["phase2_immediate"], flush=True)
    # cleanup any successes from immediate
    for x in rec2:
        if x["ok"]:
            try: Sandbox.connect(x["sid"]).kill()
            except Exception: pass

    # wait 3s, retry failed concurrent
    time.sleep(3.0)
    fail_ids = [x["i"] for x in fail2]
    ok3 = {}
    if fail_ids:
        rec3 = []
        with cf.ThreadPoolExecutor(max_workers=50) as ex:
            futs = [ex.submit(one_create, i) for i in fail_ids]
            for f in cf.as_completed(futs):
                info, sb = f.result()
                rec3.append(info)
                if sb is not None: ok3[info["i"]] = sb
        errs3 = [x for x in rec3 if not x["ok"]]
        R["phase3_retry_after_3s"] = {"ok": len(ok3), "fail": len(errs3),
                                      "err_kinds": sorted({x.get("error", "")[:120] for x in errs3})[:5]}
    else:
        R["phase3_retry_after_3s"] = {"ok": 0, "fail": 0, "note": "no failures in phase2"}
    print("phase3 retry:", R["phase3_retry_after_3s"], flush=True)

    # verify markers on phase3 successes
    def chk(i, sb):
        try:
            return i, sb.commands.run("cat /mnt/marker.txt 2>/dev/null || echo MISSING", user="root", cwd="/root", timeout=20).stdout.strip()
        except Exception as e:
            return i, f"err {e}"
    ok_mark = 0; bad_mark = []
    if ok3:
        with cf.ThreadPoolExecutor(max_workers=50) as ex:
            for i, out in ex.map(lambda kv: chk(kv[0], kv[1]), ok3.items()):
                if out == f"d4-{TAG}-{i}": ok_mark += 1
                else: bad_mark.append((i, out[:100]))
    R["verify"] = {"markers_ok": ok_mark, "of": len(ok3), "bad": bad_mark[:5]}
    print("verify:", R["verify"], flush=True)

    # kill all
    for sb in ok3.values():
        try: sb.kill()
        except Exception: pass
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(R, f, ensure_ascii=False, indent=2)
    print("SAVED", OUT)


if __name__ == "__main__":
    main()
