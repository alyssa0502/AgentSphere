# -*- coding: utf-8 -*-
import json, os, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
info = json.load(open("fio_sfs_sandbox_1225.json", encoding="utf-8"))
os.environ["E2B_API_URL"] = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
os.environ["E2B_SANDBOX_URL"] = info["gw"]
from e2b import Sandbox
sb = Sandbox.connect(info["sandbox_id"], timeout=3600)
F = "/data/person-agent/fio_bench_1225/seq_write_1m_qd16"
res = []
for rw in ("randread", "randwrite"):
    for qd in (1, 8, 32):
        name = f"{rw}_4k_qd{qd}"
        cmd = (f"fio --name={name} --filename={F} --rw={rw} --bs=4k --size=1G --numjobs=1 --ioengine=libaio "
               f"--iodepth={qd} --direct=1 --group_reporting --output-format=json --output=/tmp/r.json --eta=never --time_based --runtime=10; cat /tmp/r.json")
        r = sb.commands.run(cmd, user="root", cwd="/root", timeout=120)
        txt = r.stdout; fj = json.loads(txt[txt.index("{"): txt.rindex("}") + 1])
        s = fj["jobs"][0][rw.replace("rand", "")]
        rec = {"rw": rw, "qd": qd, "iops": round(s["iops"], 1), "bw_MiB_s": round(s["bw_bytes"] / 1048576, 2),
               "lat_mean_ms": round(s["clat_ns"]["mean"] / 1e6, 2),
               "lat_p99_ms": round(s["clat_ns"]["percentile"]["99.000000"] / 1e6, 2)}
        res.append(rec); print(rec, flush=True)
json.dump(res, open("fio_sfs_rand4k_1225.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
