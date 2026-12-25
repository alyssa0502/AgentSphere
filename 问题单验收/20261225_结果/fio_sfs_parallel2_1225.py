# -*- coding: utf-8 -*-
"""Control experiment: 2 sandboxes on the same SFS Turbo share run seq write/read 1M qd16 concurrently.
If aggregate ~= 2x single (~120 MiB/s each) -> per-sandbox link cap; if aggregate stays ~120 -> share cap."""
import json, os, sys, time, urllib.request, urllib.error, threading
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
KEY = os.environ["E2B_API_KEY"]
GW = "https://agent-gateway-x3x9-mrsdizlege.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
REF = "eefda6e5-e222-479b-b6db-24a73fca0878:ddf2eaa8-76f5-46f9-8457-59e8f7654984"
SFS = "23276952-f76e-11f1-b602-fa16520f410a"
MOUNT = "/data/person-agent"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fio_sfs_parallel2_1225.json")
info = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fio_sfs_sandbox_1225.json"), encoding="utf-8"))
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

# create sb2 on /test/test2
body = {"templateID": REF, "timeout": 1200, "metadata": {"bench": "fio-sfs-par2"},
        "storageConfig": {"sfsTurboMounts": [{"sfsTurboId": SFS, "sharePath": "/test/test2", "mountDir": MOUNT}]}}
st, b = req("POST", "/sandboxes", body)
print("create sb2:", st, json.dumps(b, ensure_ascii=False)[:200], flush=True)
sid2 = b["sandboxID"]
sb1 = Sandbox.connect(info["sandbox_id"], timeout=3600)
sb2 = Sandbox.connect(sid2, timeout=1200)
try:
    # install fio on sb2 (huawei mirror)
    r = sb2.commands.run("sed -i 's|http://deb.debian.org/debian|https://mirrors.huaweicloud.com/debian|g; s|http://deb.debian.org/debian-security|https://mirrors.huaweicloud.com/debian-security|g' /etc/apt/sources.list.d/debian.sources; export DEBIAN_FRONTEND=noninteractive; apt-get update -qq 2>&1 | tail -1; apt-get install -y -qq --no-install-recommends fio 2>&1 | tail -1; which fio; fio --version", user="root", cwd="/root", timeout=240)
    print("sb2 fio:", r.stdout.strip().splitlines()[-2:], flush=True)
    for sb, tag in ((sb1, "sb1"), (sb2, "sb2")):
        sb.commands.run(f"mkdir -p {MOUNT}/fio_par_1225 && rm -f {MOUNT}/fio_par_1225/*", user="root", cwd="/root", timeout=30)

    def run_pair(rw, fname, size="1G"):
        res = {}
        def one(sb, tag):
            t0 = time.time()
            r = sb.commands.run(
                f"fio --name=par_{rw} --filename={MOUNT}/fio_par_1225/{fname} --rw={rw} --bs=1M --size={size} "
                f"--numjobs=1 --ioengine=libaio --iodepth=16 --direct=1 --group_reporting --output-format=json "
                f"--output=/tmp/par.json --eta=never; echo __JSON__; cat /tmp/par.json",
                user="root", cwd="/root", timeout=180)
            wall = time.time() - t0
            txt = r.stdout
            fj = json.loads(txt[txt.index("{"): txt.rindex("}") + 1])
            j = fj["jobs"][0]
            s = j.get("write" if "write" in rw else "read")
            res[tag] = {"bw_MiB_s": round(s["bw_bytes"] / 1048576, 2), "iops": round(s["iops"], 1), "wall_s": round(wall, 2)}
        t0 = time.time()
        th = [threading.Thread(target=one, args=(sb1, "sb1")), threading.Thread(target=one, args=(sb2, "sb2"))]
        [t.start() for t in th]; [t.join() for t in th]
        res["wall_s"] = round(time.time() - t0, 2)
        res["aggregate_MiB_s"] = round(res["sb1"]["bw_MiB_s"] + res["sb2"]["bw_MiB_s"], 2)
        print(f"== {rw} 2-sandbox parallel: sb1={res['sb1']['bw_MiB_s']} sb2={res['sb2']['bw_MiB_s']} agg={res['aggregate_MiB_s']} MiB/s wall={res['wall_s']}s", flush=True)
        return res

    out = {"sb1": info["sandbox_id"], "sb2": sid2, "share": SFS, "dirs": ["/test/test1", "/test/test2"]}
    out["write"] = run_pair("write", "par_write_1g")
    out["read"] = run_pair("read", "par_write_1g")
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("SAVED", OUT)
finally:
    try:
        sb2.kill(); print("sb2 killed", sid2)
    except Exception as e:
        print("sb2 kill err", e)
        print(req("DELETE", f"/sandboxes/{sid2}"))
