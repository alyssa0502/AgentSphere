# -*- coding: utf-8 -*-
import json, os, sys, time
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
info = json.load(open("fio_sfs_sandbox_1225.json", encoding="utf-8"))
os.environ["E2B_API_URL"] = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
os.environ["E2B_SANDBOX_URL"] = info["gw"]
from e2b import Sandbox
sb = Sandbox.connect(info["sandbox_id"], timeout=3600)
W = "/data/person-agent/fio_bench_1225"
def run(cmd, timeout=120):
    t0 = time.time(); r = sb.commands.run(cmd, user="root", cwd="/root", timeout=timeout); return r.stdout.strip(), round(time.time()-t0, 2)
def eth():
    r = sb.commands.run("cat /proc/net/dev | grep eth0", user="root", cwd="/root", timeout=20)
    p = r.stdout.split(":")[1].split(); return int(p[0]), int(p[8])
base = f"fio --name=cr --filename={W}/cache_128m.bin --rw=read --bs=1M --size=128M --ioengine=psync --direct=0 --invalidate=0 --eta=never 2>&1 | grep -E 'bw=' | tail -1"
print("write 128M:", run(f"fio --name=cw --filename={W}/cache_128m.bin --rw=write --bs=1M --size=128M --ioengine=psync --direct=0 --invalidate=0 --end_fsync=1 --eta=never 2>&1 | grep -E 'bw=' | tail -1")[0])
run("sync; echo 3 > /proc/sys/vm/drop_caches")
for label in ("cold", "warm1", "warm2"):
    rx0, tx0 = eth(); out, w = run(base); rx1, tx1 = eth()
    print(f"== {label}: wall={w}s eth0_rx={(rx1-rx0)/1048576:.1f}MiB  {out}")
run(f"rm -f {W}/cache_128m.bin")
