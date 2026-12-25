# -*- coding: utf-8 -*-
"""Install package / software startup test: install package & run app from sandbox system disk (overlay 30G)
vs from SFS Turbo (NFS mount /data/person-agent).
Phases: prep (local fio baseline + download wheels + copy to SFS + tar)
        install (4 combos: wheels local/SFS x venv local/SFS)
        startup (uvicorn cold/warm startup + import timing + NFS RPC stats)
        cleanup (remove SFS files + kill sandbox)
Usage: python pkg_startup_1225.py prep|install|startup|cleanup
"""
import json, os, re, sys, time
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
info = json.load(open(os.path.join(HERE, "pkg_sandbox_1225.json"), encoding="utf-8"))
os.environ["E2B_API_URL"] = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
os.environ["E2B_SANDBOX_URL"] = info["gw"]
from e2b import Sandbox
OUT = os.path.join(HERE, "pkg_startup_results_1225.json")
SFS = "/data/person-agent"
PKGS = "fastapi uvicorn sqlalchemy pydantic numpy pandas httpx"
INDEX = "https://mirrors.aliyun.com/pypi/simple/"
APP = '''import numpy, pandas, sqlalchemy, httpx
from fastapi import FastAPI
app = FastAPI()
@app.get("/health")
def health():
    return {"ok": True, "n": int(pandas.DataFrame({"a": [1, 2, 3]}).shape[0])}
'''

def load():
    if os.path.exists(OUT):
        return json.load(open(OUT, encoding="utf-8"))
    return {"sandbox_id": info["sandbox_id"], "sfs": SFS, "phases": {}}

def save(d):
    json.dump(d, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

def sh(sb, cmd, timeout=300):
    return sb.commands.run(cmd, user="root", cwd="/root", timeout=timeout)

def snap(sb):
    r = sh(sb, "echo __ND__; cat /proc/net/dev | grep eth0; echo __MS__; grep -E '^\\s+(READ|WRITE|COMMIT|GETATTR|LOOKUP|ACCESS|OPEN|CLOSE|SETATTR):' /proc/self/mountstats", 30)
    txt = r.stdout
    nd = txt.split("__ND__")[1].split("__MS__")[0]
    p = nd.split(":")[1].split()
    ops = {}
    for line in txt.split("__MS__")[1].splitlines():
        m = re.match(r"\s+([A-Z_]+):\s+(.*)", line)
        if m:
            ops[m.group(1)] = [int(x) for x in m.group(2).split()]
    return {"eth_rx": int(p[0]), "eth_tx": int(p[8]), "ops": ops}

def ops_delta(a, b):
    out = {}
    for op in b["ops"]:
        if op in a["ops"]:
            d = [y - x for x, y in zip(a["ops"][op], b["ops"][op])]
            if any(d):
                out[op] = d[0]
        else:
            out[op] = b["ops"][op][0]
    return out

def phase_prep(sb, R):
    res = {}
    # install fio for local disk baseline
    r = sh(sb, "sed -i 's|http://deb.debian.org/debian|https://mirrors.huaweicloud.com/debian|g; s|http://deb.debian.org/debian-security|https://mirrors.huaweicloud.com/debian-security|g' /etc/apt/sources.list.d/debian.sources; export DEBIAN_FRONTEND=noninteractive; apt-get update -qq 2>&1 | tail -1; apt-get install -y -qq --no-install-recommends fio 2>&1 | tail -1; which fio; fio --version", 240)
    print("fio:", r.stdout.strip().splitlines()[-1], flush=True)
    # local disk fio baseline (overlay 30G)
    for name, rw in (("local_seq_write_1m_qd16", "write"), ("local_seq_read_1m_qd16", "read")):
        fn = "/root/fio_local.bin"
        cmd = (f"mkdir -p /root/fio_local; fio --name={name} --filename={fn} --rw={rw} --bs=1M --size=1G --numjobs=1 "
               f"--ioengine=libaio --iodepth=16 --direct=1 --group_reporting --output-format=json --output=/tmp/lf.json --eta=never; "
               f"echo __JSON__; cat /tmp/lf.json")
        r = sh(sb, cmd, 180)
        fj = json.loads(r.stdout[r.stdout.index("{"): r.stdout.rindex("}") + 1])
        s = fj["jobs"][0]["write" if rw == "write" else "read"]
        res[name] = {"bw_MiB_s": round(s["bw_bytes"] / 1048576, 2), "iops": round(s["iops"], 1),
                     "lat_mean_ms": round(s["clat_ns"]["mean"] / 1e6, 2)}
        print(name, res[name], flush=True)
    sh(sb, "rm -f /root/fio_local.bin", 30)
    # download wheels
    t0 = time.time()
    r = sh(sb, f"rm -rf /root/wheels /root/wheels.tar.gz {SFS}/wheels {SFS}/wheels.tar.gz; mkdir -p /root/wheels; "
               f"pip download -d /root/wheels -i {INDEX} --trusted-host mirrors.aliyun.com --no-cache-dir {PKGS} 2>&1 | tail -4; "
               f"ls /root/wheels | wc -l; du -sm /root/wheels", 240)
    res["pip_download_s"] = round(time.time() - t0, 2)
    res["pip_download_out"] = r.stdout.strip()[-600:]
    print("download:", res["pip_download_s"], "s", res["pip_download_out"].replace("\n", " | "), flush=True)
    # copy wheels to SFS + tar
    r = sh(sb, f"S=$(date +%s%N); cp -r /root/wheels {SFS}/wheels; E=$(date +%s%N); echo CP_MS=$(( (E-S)/1000000 )); "
               f"tar -czf /root/wheels.tar.gz -C /root wheels; cp /root/wheels.tar.gz {SFS}/wheels.tar.gz; "
               f"ls -la /root/wheels.tar.gz {SFS}/wheels.tar.gz; find /root/wheels -type f | wc -l; du -sm {SFS}/wheels", 120)
    res["copy_to_sfs"] = r.stdout.strip()
    print("copy:", res["copy_to_sfs"].replace("\n", " | "), flush=True)
    R["phases"]["prep"] = res
    save(R)

def phase_install(sb, R):
    combos = [
        ("local_wheels__local_venv", "/root/wheels", "/opt/app_local"),
        ("sfs_wheels__local_venv", f"{SFS}/wheels", "/opt/app_local_from_sfs"),
        ("local_wheels__sfs_venv", "/root/wheels", f"{SFS}/app_sfs"),
        ("sfs_wheels__sfs_venv", f"{SFS}/wheels", f"{SFS}/app_sfs_all"),
    ]
    res = []
    for name, wheels, venv in combos:
        print(f"\n=== install {name}: wheels={wheels} venv={venv} ===", flush=True)
        cmd = (f"rm -rf {venv}; "
               f"S=$(date +%s%N); python3 -m venv {venv}; M=$(date +%s%N); "
               f"{venv}/bin/pip install -q --no-index --find-links={wheels} --no-cache-dir {PKGS} 2>&1 | tail -3; E=$(date +%s%N); "
               f"echo VENV_MS=$(( (M-S)/1000000 )) INSTALL_MS=$(( (E-M)/1000000 )) TOTAL_MS=$(( (E-S)/1000000 )); "
               f"echo FILES=$(find {venv} | wc -l) SIZE_MB=$(du -sm {venv} | cut -f1); "
               f"{venv}/bin/python -c 'import fastapi, uvicorn, sqlalchemy, pydantic, numpy, pandas, httpx; print(\"IMPORT_OK\")'")
        r = sh(sb, cmd, 300)
        out = r.stdout.strip()
        print(out, flush=True)
        if r.stderr.strip():
            print("STDERR:", r.stderr.strip()[-300:], flush=True)
        rec = {"combo": name, "wheels": wheels, "venv": venv, "raw": out}
        for k in ("VENV_MS", "INSTALL_MS", "TOTAL_MS", "FILES", "SIZE_MB"):
            m = re.search(k + r"=(\d+)", out)
            if m:
                rec[k.lower()] = int(m.group(1))
        rec["import_ok"] = "IMPORT_OK" in out
        res.append(rec)
        R["phases"].setdefault("install", [])
        R["phases"]["install"] = res
        save(R)
    return res

def phase_startup(sb, R):
    # write app.py into each venv's parent app dir
    app_dirs = {
        "local": "/opt/app_local",
        "local_from_sfs": "/opt/app_local_from_sfs",
        "sfs": f"{SFS}/app_sfs",
        "sfs_all": f"{SFS}/app_sfs_all",
    }
    for k, d in app_dirs.items():
        r = sh(sb, f"mkdir -p {d}; cat > {d}/app.py <<'PY'\n{APP}PY\nwc -l {d}/app.py", 30)
    res = {"uvicorn": {}, "import": {}}

    def start_once(venv, appdir, cold):
        if cold:
            sh(sb, "sync; echo 3 > /proc/sys/vm/drop_caches", 30)
        s0 = snap(sb)
        cmd = (f"cd {appdir}; S=$(date +%s%N); {venv}/bin/python -m uvicorn app:app --host 127.0.0.1 --port 18080 --log-level warning >/tmp/uv.log 2>&1 & "
               f"PID=$!; OK=0; for i in $(seq 1 600); do if curl -sf --max-time 1 -o /dev/null http://127.0.0.1:18080/health; then OK=1; break; fi; sleep 0.02; done; "
               f"E=$(date +%s%N); kill $PID 2>/dev/null; wait $PID 2>/dev/null; echo START_MS=$(( (E-S)/1000000 )) OK=$OK")
        r = sh(sb, cmd, 120)
        s1 = snap(sb)
        m = re.search(r"START_MS=(\d+) OK=(\d+)", r.stdout)
        rec = {"ms": int(m.group(1)) if m else None, "ok": bool(m and m.group(2) == "1"),
               "nfs_ops": ops_delta(s0, s1),
               "eth_rx_MiB": round((s1["eth_rx"] - s0["eth_rx"]) / 1048576, 2)}
        return rec

    for tag, venv, appdir in (("local", "/opt/app_local", "/opt/app_local"),
                              ("sfs", f"{SFS}/app_sfs", f"{SFS}/app_sfs")):
        runs = []
        for i in range(3):
            rec = start_once(venv, appdir, cold=True)
            rec["mode"] = "cold"; rec["run"] = i + 1
            runs.append(rec)
            print(f"uvicorn {tag} cold#{i+1}: {rec['ms']}ms ok={rec['ok']} nfs={rec['nfs_ops']} rx={rec['eth_rx_MiB']}MiB", flush=True)
        for i in range(2):
            rec = start_once(venv, appdir, cold=False)
            rec["mode"] = "warm"; rec["run"] = i + 1
            runs.append(rec)
            print(f"uvicorn {tag} warm#{i+1}: {rec['ms']}ms ok={rec['ok']} nfs={rec['nfs_ops']} rx={rec['eth_rx_MiB']}MiB", flush=True)
        res["uvicorn"][tag] = runs
        R["phases"]["startup"] = res
        save(R)

    # import-only timing (process start -> imports done)
    code = "import time; t=time.time(); import fastapi, uvicorn, sqlalchemy, pydantic, numpy, pandas, httpx; print('IMPORT_MS='+str(int((time.time()-t)*1000)))"
    for tag, venv in (("local", "/opt/app_local"), ("sfs", f"{SFS}/app_sfs")):
        runs = []
        for mode in ("cold", "cold", "cold", "warm", "warm"):
            if mode == "cold":
                sh(sb, "sync; echo 3 > /proc/sys/vm/drop_caches", 30)
            s0 = snap(sb)
            r = sh(sb, f"{venv}/bin/python -c \"{code}\"", 120)
            s1 = snap(sb)
            m = re.search(r"IMPORT_MS=(\d+)", r.stdout)
            rec = {"mode": mode, "ms": int(m.group(1)) if m else None, "nfs_ops": ops_delta(s0, s1),
                   "eth_rx_MiB": round((s1["eth_rx"] - s0["eth_rx"]) / 1048576, 2)}
            runs.append(rec)
            print(f"import {tag} {mode}: {rec['ms']}ms nfs={rec['nfs_ops']} rx={rec['eth_rx_MiB']}MiB", flush=True)
        res["import"][tag] = runs
        R["phases"]["startup"] = res
        save(R)

    # tar extract test: same tarball on local disk vs on SFS
    tar_res = {}
    for tag, src in (("local", "/root/wheels.tar.gz"), ("sfs", f"{SFS}/wheels.tar.gz")):
        r = sh(sb, f"rm -rf /root/x_{tag}; mkdir -p /root/x_{tag}; sync; echo 3 > /proc/sys/vm/drop_caches; "
                   f"S=$(date +%s%N); tar -xzf {src} -C /root/x_{tag}; E=$(date +%s%N); echo TAR_MS=$(( (E-S)/1000000 )); find /root/x_{tag} -type f | wc -l", 120)
        m = re.search(r"TAR_MS=(\d+)", r.stdout)
        tar_res[tag] = {"ms": int(m.group(1)) if m else None, "raw": r.stdout.strip()}
        print(f"tar extract from {tag}: {tar_res[tag]}", flush=True)
    res["tar_extract"] = tar_res
    R["phases"]["startup"] = res
    save(R)

def phase_cleanup(sb, R):
    r = sh(sb, f"rm -rf {SFS}/wheels {SFS}/wheels.tar.gz {SFS}/app_sfs {SFS}/app_sfs_all /root/wheels /root/wheels.tar.gz /root/x_local /root/x_sfs /opt/app_local /opt/app_local_from_sfs; ls -la {SFS} | head -10", 60)
    print(r.stdout)
    try:
        sb.kill(); print("killed", info["sandbox_id"])
    except Exception as e:
        print("kill err", e)

def main():
    phase = sys.argv[1] if len(sys.argv) > 1 else "prep"
    sb = Sandbox.connect(info["sandbox_id"], timeout=3600)
    R = load()
    if phase == "prep":
        phase_prep(sb, R)
    elif phase == "install":
        phase_install(sb, R)
    elif phase == "startup":
        phase_startup(sb, R)
    elif phase == "cleanup":
        phase_cleanup(sb, R)
    print("SAVED", OUT)

if __name__ == "__main__":
    main()
