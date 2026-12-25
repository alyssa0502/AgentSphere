# -*- coding: utf-8 -*-
"""Multi-sandbox bandwidth allocation test on one SFS Turbo share (23276952..., /test/test1..4).
4 sandboxes mount share root '/' -> /data (so all dirs visible). Scenarios:
  1) W-diff-dir: 4 sandboxes write own 1GiB file in own dir (fixed size, direct 1M qd16)
  2) R-diff-dir: 4 sandboxes read own file in own dir (time_based 12s)
  3) R-same-file: 4 sandboxes read the SAME file in /test/test1 (time_based 12s)
  4) W-same-dir: 4 sandboxes write separate 256M files in the SAME dir /test/test1 (time_based 12s)
  5) R-same-dir-difffile: 4 sandboxes read those separate files in /test/test1 (time_based 12s)
  6) R-same-file-N2: 2 sandboxes read the same file (time_based 12s)
"""
import json, os, sys, time, threading, urllib.request, urllib.error
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
KEY = os.environ["E2B_API_KEY"]
GW = "https://agent-gateway-x3x9-mrsdizlege.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
REF = "eefda6e5-e222-479b-b6db-24a73fca0878:ddf2eaa8-76f5-46f9-8457-59e8f7654984"
SFS = "23276952-f76e-11f1-b602-fa16520f410a"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fio_sfs_multidir_1225.json")
os.environ["E2B_API_URL"] = BASE
os.environ["E2B_SANDBOX_URL"] = GW
from e2b import Sandbox

def req(m, p, b=None, t=60):
    d = json.dumps(b).encode() if b is not None else None
    r = urllib.request.Request(BASE + p, data=d, method=m, headers={"X-API-KEY": KEY, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=t) as resp:
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw.strip() else None)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:400]
    except Exception as e:
        return "EXC", repr(e)

N = 4
sids = []
for i in range(N):
    body = {"templateID": REF, "timeout": 1800, "metadata": {"bench": f"fio-multi-{i}"},
            "storageConfig": {"sfsTurboMounts": [{"sfsTurboId": SFS, "sharePath": "/", "mountDir": "/data"}]}}
    st, b = req("POST", "/sandboxes", body)
    sid = b.get("sandboxID") if isinstance(b, dict) else None
    print(f"create sb{i+1}: {st} {sid}", flush=True)
    if not sid:
        print("FAIL", b); sys.exit(1)
    sids.append(sid)

sbs = [Sandbox.connect(sid, timeout=1800) for sid in sids]
print("connected all", flush=True)

# install fio in parallel
def install(i):
    sb = sbs[i]
    r = sb.commands.run(
        "sed -i 's|http://deb.debian.org/debian|https://mirrors.huaweicloud.com/debian|g; "
        "s|http://deb.debian.org/debian-security|https://mirrors.huaweicloud.com/debian-security|g' "
        "/etc/apt/sources.list.d/debian.sources; export DEBIAN_FRONTEND=noninteractive; "
        "apt-get update -qq 2>&1 | tail -1; apt-get install -y -qq --no-install-recommends fio 2>&1 | tail -1; "
        "which fio; fio --version", user="root", cwd="/root", timeout=240)
    return i, r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr[-200:]
with __import__("concurrent.futures").futures.ThreadPoolExecutor(max_workers=N) as ex:
    for i, v in ex.map(install, range(N)):
        print(f"fio sb{i+1}: {v}", flush=True)

def sh(i, cmd, timeout=120):
    return sbs[i].commands.run(cmd, user="root", cwd="/root", timeout=timeout)

# prepare dirs & clean via sb0 (root mount)
W = "/data/test"
r = sh(0, "for d in test1 test2 test3 test4; do mkdir -p /data/test/$d/fio_multi_1225 && rm -f /data/test/$d/fio_multi_1225/*; done; ls -d /data/test/test*/fio_multi_1225", 60)
print("prep:", r.stdout.replace("\n", " "), flush=True)

def fio_cmd(path, rw, size, runtime=None, bs="1M", qd=16, name="job"):
    parts = [f"fio --name={name} --filename={path} --rw={rw} --bs={bs} --size={size} --numjobs=1",
             f"--ioengine=libaio --iodepth={qd} --direct=1 --group_reporting --output-format=json",
             "--output=/tmp/m.json --eta=never --randrepeat=0 --norandommap=1"]
    if runtime:
        parts += ["--time_based", f"--runtime={runtime}"]
    return " ".join(parts) + "; echo __JSON__; cat /tmp/m.json"

def one(i, path, rw, size, runtime=None, name="job"):
    t0 = time.time()
    r = sh(i, fio_cmd(path, rw, size, runtime, name=name), 180)
    wall = time.time() - t0
    txt = r.stdout
    fj = json.loads(txt[txt.index("{"): txt.rindex("}") + 1])
    j = fj["jobs"][0]
    s = j.get("write" if "write" in rw else "read")
    return {"sb": i + 1, "bw_MiB_s": round(s["bw_bytes"] / 1048576, 2), "iops": round(s["iops"], 1),
            "lat_mean_ms": round(s["clat_ns"]["mean"] / 1e6, 2), "wall_s": round(wall, 2)}

def scenario(name, idxs, path_fn, rw, size, runtime=None, fname="job"):
    res = {}
    def work(i):
        res[i] = one(i, path_fn(i), rw, size, runtime, name=f"{fname}_{i+1}")
    t0 = time.time()
    th = [threading.Thread(target=work, args=(i,)) for i in idxs]
    [t.start() for t in th]; [t.join() for t in th]
    wall = round(time.time() - t0, 2)
    agg = round(sum(v["bw_MiB_s"] for v in res.values()), 2)
    out = {"scenario": name, "n": len(idxs), "rw": rw, "size": size, "runtime": runtime,
           "wall_s": wall, "aggregate_MiB_s": agg,
           "per_sb": [res[i] for i in sorted(res)]}
    print(f"== {name}: n={len(idxs)} agg={agg} MiB/s wall={wall}s  " +
          " ".join(f"sb{v['sb']}={v['bw_MiB_s']}" for v in out["per_sb"]), flush=True)
    return out

results = {"share": SFS, "sandboxes": sids, "started_at": time.strftime("%Y-%m-%d %H:%M:%S"), "scenarios": []}

# 1) W-diff-dir: fixed 1GiB write per sandbox in own dir (also creates files for read tests)
results["scenarios"].append(scenario(
    "W-diff-dir (4 sandboxes, own 1GiB file, own dir /test/test1..4)", list(range(N)),
    lambda i: f"{W}/test{i+1}/fio_multi_1225/own_1g.bin", "write", "1G", None, "wdiff"))
json.dump(results, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

# 2) R-diff-dir: each reads own file in own dir
results["scenarios"].append(scenario(
    "R-diff-dir (4 sandboxes, own 1GiB file, own dir)", list(range(N)),
    lambda i: f"{W}/test{i+1}/fio_multi_1225/own_1g.bin", "read", "1G", 12, "rdiff"))
json.dump(results, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

# 3) R-same-file: all 4 read the SAME file in /test/test1
results["scenarios"].append(scenario(
    "R-same-file (4 sandboxes, SAME 1GiB file in /test/test1)", list(range(N)),
    lambda i: f"{W}/test1/fio_multi_1225/own_1g.bin", "read", "1G", 12, "rsamefile"))
json.dump(results, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

# 4) W-same-dir: 4 sandboxes write separate 256M files in the SAME dir /test/test1
results["scenarios"].append(scenario(
    "W-same-dir (4 sandboxes, separate 256M files, SAME dir /test/test1)", list(range(N)),
    lambda i: f"{W}/test1/fio_multi_1225/w_sb{i+1}.bin", "write", "256M", 12, "wsamedir"))
json.dump(results, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

# 5) R-same-dir-difffile: 4 sandboxes read those separate files in /test/test1
results["scenarios"].append(scenario(
    "R-same-dir-difffile (4 sandboxes, separate 256M files, SAME dir /test/test1)", list(range(N)),
    lambda i: f"{W}/test1/fio_multi_1225/w_sb{i+1}.bin", "read", "256M", 12, "rsamedir"))
json.dump(results, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

# 6) R-same-file N=2
results["scenarios"].append(scenario(
    "R-same-file N=2 (2 sandboxes, SAME 1GiB file in /test/test1)", [0, 1],
    lambda i: f"{W}/test1/fio_multi_1225/own_1g.bin", "read", "1G", 12, "rsamefile2"))
json.dump(results, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

# cleanup files + kill
try:
    r = sh(0, "rm -rf /data/test/test1/fio_multi_1225 /data/test/test2/fio_multi_1225 /data/test/test3/fio_multi_1225 /data/test/test4/fio_multi_1225; echo CLEAN_DONE", 60)
    print(r.stdout.strip(), flush=True)
except Exception as e:
    print("clean err", e)
for i, sb in enumerate(sbs):
    try:
        sb.kill(); print(f"killed sb{i+1} {sids[i]}", flush=True)
    except Exception as e:
        print("kill err", i, e)
results["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
json.dump(results, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("SAVED", OUT)
