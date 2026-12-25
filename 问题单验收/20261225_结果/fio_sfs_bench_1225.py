# -*- coding: utf-8 -*-
"""Single-sandbox fio benchmark on SFS Turbo (NFSv3) mount /data/person-agent.
Runs pure write / pure read suites (seq + rand, direct + buffered, queue/job scaling),
collects fio JSON + /proc/net/dev + /proc/self/mountstats deltas."""
import json, os, re, sys, time
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

info = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fio_sfs_sandbox_1225.json"), encoding="utf-8"))
os.environ["E2B_API_URL"] = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
os.environ["E2B_SANDBOX_URL"] = info["gw"]
from e2b import Sandbox

MOUNT = "/data/person-agent"
WORK = MOUNT + "/fio_bench_1225"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fio_sfs_results_1225.json")

sb = Sandbox.connect(info["sandbox_id"], timeout=3600)

# test definitions: name, rw, bs, size, numjobs, iodepth, direct, runtime, end_fsync, ioengine
G = "1G"
TESTS = [
    # --- sequential write (direct) ---
    dict(t="seq_write_1m_qd1",   rw="write", bs="1M", size=G, numjobs=1, iodepth=1,  direct=1, ioengine="libaio", desc="顺序写 1M 队列深度1 直写"),
    dict(t="seq_write_1m_qd16",  rw="write", bs="1M", size=G, numjobs=1, iodepth=16, direct=1, ioengine="libaio", desc="顺序写 1M 队列深度16 直写"),
    dict(t="seq_write_1m_qd32",  rw="write", bs="1M", size=G, numjobs=1, iodepth=32, direct=1, ioengine="libaio", desc="顺序写 1M 队列深度32 直写"),
    dict(t="seq_write_4m_qd16",  rw="write", bs="4M", size=G, numjobs=1, iodepth=16, direct=1, ioengine="libaio", desc="顺序写 4M 队列深度16 直写"),
    dict(t="seq_write_64k_qd16", rw="write", bs="64K", size=G, numjobs=1, iodepth=16, direct=1, ioengine="libaio", desc="顺序写 64K 队列深度16 直写"),
    dict(t="seq_write_1m_qd16_nj4", rw="write", bs="1M", size="256M", numjobs=4, iodepth=16, direct=1, ioengine="libaio", desc="顺序写 1M 4进程×深度16 直写"),
    dict(t="seq_write_1m_qd16_nj8", rw="write", bs="1M", size="128M", numjobs=8, iodepth=16, direct=1, ioengine="libaio", desc="顺序写 1M 8进程×深度16 直写"),
    dict(t="seq_write_1m_psync",  rw="write", bs="1M", size=G, numjobs=1, iodepth=1,  direct=1, ioengine="psync",  desc="顺序写 1M 同步IO psync 直写"),
    # --- sequential read (direct) ---
    dict(t="seq_read_1m_qd1",    rw="read", bs="1M", size=G, numjobs=1, iodepth=1,  direct=1, ioengine="libaio", file="seq_write_1m_qd1", desc="顺序读 1M 队列深度1 直读"),
    dict(t="seq_read_1m_qd16",   rw="read", bs="1M", size=G, numjobs=1, iodepth=16, direct=1, ioengine="libaio", file="seq_write_1m_qd16", desc="顺序读 1M 队列深度16 直读"),
    dict(t="seq_read_1m_qd32",   rw="read", bs="1M", size=G, numjobs=1, iodepth=32, direct=1, ioengine="libaio", file="seq_write_1m_qd32", desc="顺序读 1M 队列深度32 直读"),
    dict(t="seq_read_4m_qd16",   rw="read", bs="4M", size=G, numjobs=1, iodepth=16, direct=1, ioengine="libaio", file="seq_write_4m_qd16", desc="顺序读 4M 队列深度16 直读"),
    dict(t="seq_read_64k_qd16",  rw="read", bs="64K", size=G, numjobs=1, iodepth=16, direct=1, ioengine="libaio", file="seq_write_64k_qd16", desc="顺序读 64K 队列深度16 直读"),
    dict(t="seq_read_1m_qd16_nj4", rw="read", bs="1M", size="256M", numjobs=4, iodepth=16, direct=1, ioengine="libaio", file="seq_write_1m_qd16_nj4", desc="顺序读 1M 4进程×深度16 直读"),
    dict(t="seq_read_1m_qd16_nj8", rw="read", bs="1M", size="128M", numjobs=8, iodepth=16, direct=1, ioengine="libaio", file="seq_write_1m_qd16_nj8", desc="顺序读 1M 8进程×深度16 直读"),
    dict(t="seq_read_1m_psync",  rw="read", bs="1M", size=G, numjobs=1, iodepth=1,  direct=1, ioengine="psync",  file="seq_write_1m_psync", desc="顺序读 1M 同步IO psync 直读"),
    # --- random 4K ---
    dict(t="rand_read_4k_qd32",  rw="randread",  bs="4k", size=G, numjobs=1, iodepth=32, direct=1, ioengine="libaio", file="seq_write_1m_qd16", runtime=15, desc="随机读 4K 队列深度32 直读 15s"),
    dict(t="rand_write_4k_qd32", rw="randwrite", bs="4k", size=G, numjobs=1, iodepth=32, direct=1, ioengine="libaio", file="seq_write_1m_qd16", runtime=15, desc="随机写 4K 队列深度32 直写 15s"),
    # --- buffered (page cache) ---
    dict(t="buf_write_1m",       rw="write", bs="1M", size=G, numjobs=1, iodepth=1, direct=0, ioengine="psync", end_fsync=1, file="buf_file_1g", desc="缓冲写 1M + end_fsync"),
    dict(t="buf_read_cold_1m",   rw="read",  bs="1M", size=G, numjobs=1, iodepth=1, direct=0, ioengine="psync", file="buf_file_1g", drop=True, desc="缓冲读 1M 冷缓存(drop_caches)"),
    dict(t="buf_read_warm_1m",   rw="read",  bs="1M", size=G, numjobs=1, iodepth=1, direct=0, ioengine="psync", file="buf_file_1g", desc="缓冲读 1M 热缓存(刚读过)"),
]

def sh(cmd, timeout=120):
    r = sb.commands.run(cmd, user="root", cwd="/root", timeout=timeout)
    return r

def parse_netdev(txt):
    out = {}
    for line in txt.splitlines():
        m = re.match(r"\s*(eth0):\s*(.*)", line)
        if m:
            p = m.group(2).split()
            out = {"rx_bytes": int(p[0]), "rx_pkts": int(p[1]), "tx_bytes": int(p[8]), "tx_pkts": int(p[9])}
    return out

def parse_mountstats(txt):
    ops = {}
    for line in txt.splitlines():
        m = re.match(r"\s+([A-Z_]+):\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", line)
        if m:
            ops[m.group(1)] = {
                "ops": int(m.group(2)), "retrans": int(m.group(3)), "timeouts": int(m.group(4)),
                "bytes": int(m.group(5)), "queue_ms": int(m.group(6)), "rtt_ms": int(m.group(7)),
                "exec_ms": int(m.group(8)), "errors": int(m.group(9)),
            }
    return ops

def snap():
    r = sh("echo __ND__; cat /proc/net/dev; echo __MS__; cat /proc/self/mountstats", 30)
    txt = r.stdout
    nd = txt.split("__ND__", 1)[1].split("__MS__", 1)[0]
    ms = txt.split("__MS__", 1)[1]
    return parse_netdev(nd), parse_mountstats(ms)

def fio_cmd(d):
    name = d["t"]
    fn = d.get("file", name)
    parts = [
        "fio",
        f"--name={name}",
        f"--filename={WORK}/{fn}",
        f"--rw={d['rw']}",
        f"--bs={d['bs']}",
        f"--size={d['size']}",
        f"--numjobs={d['numjobs']}",
        f"--ioengine={d['ioengine']}",
        f"--iodepth={d['iodepth']}",
        f"--direct={d['direct']}",
        "--group_reporting",
        "--output-format=json",
        f"--output=/tmp/fio_{name}.json",
        "--eta=never",
        "--randrepeat=0",
        "--norandommap=1",
    ]
    if d.get("runtime"):
        parts += ["--time_based", f"--runtime={d['runtime']}"]
    if d.get("end_fsync"):
        parts += ["--end_fsync=1"]
    return " ".join(parts) + f"; echo __RC__=$?; echo __JSON__; cat /tmp/fio_{name}.json"

def summarize(d, fj):
    jobs = fj.get("jobs", [])
    rw = d["rw"]
    key = "write" if "write" in rw else "read"
    # with group_reporting normally 1 job; sum defensively
    agg = {"bw_bytes_s": 0.0, "iops": 0.0, "io_bytes": 0, "total_ios": 0, "runtime_ms": 0.0,
           "clat_mean_us": None, "clat_p99_us": None, "lat_mean_us": None, "lat_p99_us": None,
           "usr_cpu": 0.0, "sys_cpu": 0.0}
    lat_samples = []
    for j in jobs:
        s = j.get(key) or {}
        agg["bw_bytes_s"] += s.get("bw_bytes", 0)
        agg["iops"] += s.get("iops", 0)
        agg["io_bytes"] += s.get("io_bytes", 0)
        agg["total_ios"] += s.get("total_ios", 0)
        agg["runtime_ms"] = max(agg["runtime_ms"], s.get("runtime", 0))
        agg["usr_cpu"] += j.get("usr_cpu", 0)
        agg["sys_cpu"] += j.get("sys_cpu", 0)
        c = s.get("clat_ns") or {}
        l = s.get("lat_ns") or {}
        if c:
            agg["clat_mean_us"] = c.get("mean", 0) / 1000.0
            pct = c.get("percentile") or {}
            agg["clat_p99_us"] = pct.get("99.000000", pct.get("99.000000000", 0)) / 1000.0
        if l:
            agg["lat_mean_us"] = l.get("mean", 0) / 1000.0
    out = {
        "test": d["t"], "desc": d["desc"], "rw": rw, "bs": d["bs"], "size": d["size"],
        "numjobs": d["numjobs"], "iodepth": d["iodepth"], "direct": d["direct"],
        "ioengine": d["ioengine"],
        "bw_MiB_s": round(agg["bw_bytes_s"] / (1024 * 1024), 2),
        "bw_MB_s": round(agg["bw_bytes_s"] / 1e6, 2),
        "iops": round(agg["iops"], 1),
        "io_MiB": round(agg["io_bytes"] / (1024 * 1024), 1),
        "total_ios": agg["total_ios"],
        "runtime_s": round(agg["runtime_ms"] / 1000.0, 2),
        "clat_mean_us": round(agg["clat_mean_us"], 1) if agg["clat_mean_us"] is not None else None,
        "clat_p99_us": round(agg["clat_p99_us"], 1) if agg["clat_p99_us"] is not None else None,
        "lat_mean_us": round(agg["lat_mean_us"], 1) if agg["lat_mean_us"] is not None else None,
        "cpu_usr": round(agg["usr_cpu"], 1), "cpu_sys": round(agg["sys_cpu"], 1),
    }
    return out

def main():
    only = set(sys.argv[1:])
    r = sh(f"mkdir -p {WORK} && rm -f {WORK}/* && df -hT {MOUNT} | tail -1 && mount | grep person-agent", 30)
    print("PREP:", r.stdout.strip().replace("\n", " | "), flush=True)
    results = {"sandbox_id": info["sandbox_id"], "mount": MOUNT, "workdir": WORK,
               "mount_line": r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "",
               "started_at": time.strftime("%Y-%m-%d %H:%M:%S"), "tests": []}
    for d in TESTS:
        if only and d["t"] not in only:
            continue
        print(f"\n=== {d['t']} : {d['desc']} ===", flush=True)
        if d.get("drop"):
            sh("sync; echo 3 > /proc/sys/vm/drop_caches", 30)
        nd0, ms0 = snap()
        t0 = time.time()
        rc = sh(fio_cmd(d), 180)
        wall = time.time() - t0
        nd1, ms1 = snap()
        txt = rc.stdout
        jb = txt.split("__JSON__")
        # fio output is on stdout
        try:
            fj = json.loads(txt[txt.index("{"): txt.rindex("}") + 1])
        except Exception as e:
            print("FIO JSON PARSE FAIL", e, "rc", rc.exit_code, "stderr", rc.stderr[-500:], "stdout", txt[:500], flush=True)
            continue
        rec = summarize(d, fj)
        rec["wall_s"] = round(wall, 2)
        # network + nfs deltas
        rx = nd1.get("rx_bytes", 0) - nd0.get("rx_bytes", 0)
        tx = nd1.get("tx_bytes", 0) - nd0.get("tx_bytes", 0)
        rec["eth0_rx_MiB"] = round(rx / (1024 * 1024), 1)
        rec["eth0_tx_MiB"] = round(tx / (1024 * 1024), 1)
        nfs = {}
        for op in ("READ", "WRITE", "COMMIT", "GETATTR", "LOOKUP", "OPEN", "CLOSE", "ACCESS", "SETATTR"):
            a = ms0.get(op, {}); b = ms1.get(op, {})
            if b.get("ops", 0) - a.get("ops", 0) > 0:
                nfs[op] = {
                    "ops": b.get("ops", 0) - a.get("ops", 0),
                    "bytes_MiB": round((b.get("bytes", 0) - a.get("bytes", 0)) / (1024 * 1024), 1),
                    "rtt_ms_sum": b.get("rtt_ms", 0) - a.get("rtt_ms", 0),
                    "retrans": b.get("retrans", 0) - a.get("retrans", 0),
                }
        rec["nfs"] = nfs
        results["tests"].append(rec)
        print(f"  bw={rec['bw_MiB_s']} MiB/s  iops={rec['iops']}  lat_mean={rec['clat_mean_us']}us  "
              f"wall={rec['wall_s']}s  eth0 rx={rec['eth0_rx_MiB']} tx={rec['eth0_tx_MiB']} MiB", flush=True)
        print("  nfs:", json.dumps(nfs, ensure_ascii=False), flush=True)
        json.dump(results, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    results["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    json.dump(results, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("\nSAVED", OUT, flush=True)

if __name__ == "__main__":
    main()
