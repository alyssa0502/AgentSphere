# -*- coding: utf-8 -*-
"""Create one sandbox (anzhu template) with SFS Turbo /test/test1 -> /data/person-agent,
probe mount/network/fio availability. Prints sandbox ID and saves to fio_sfs_sandbox_1225.json."""
import json, os, sys, time, urllib.request, urllib.error
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = os.environ.get("E2B_API_URL", "https://agentsandbox.cn-north-4.myhuaweicloud.com").rstrip("/")
KEY = os.environ["E2B_API_KEY"]
GW = os.environ.get("E2B_SANDBOX_URL", "https://agent-gateway-x3x9-mrsdizlege.agentgateway.cn-north-4.huaweicloud-agentnetwork.com").rstrip("/")
REF = "eefda6e5-e222-479b-b6db-24a73fca0878:ddf2eaa8-76f5-46f9-8457-59e8f7654984"
SFS = "23276952-f76e-11f1-b602-fa16520f410a"
MOUNT = "/data/person-agent"
SHARE_PATH = "/test/test1"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fio_sfs_sandbox_1225.json")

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

body = {
    "templateID": REF,
    "timeout": 3600,
    "metadata": {"bench": "fio-sfs-single", "ts": time.strftime("%Y%m%d%H%M%S")},
    "storageConfig": {"sfsTurboMounts": [{"sfsTurboId": SFS, "sharePath": SHARE_PATH, "mountDir": MOUNT}]},
}
t0 = time.time()
st, b = req("POST", "/sandboxes", body)
print("POST", st, f"{time.time()-t0:.2f}s", json.dumps(b, ensure_ascii=False)[:400])
sid = b.get("sandboxID") if isinstance(b, dict) else None
if not sid:
    sys.exit(1)

os.environ["E2B_API_URL"] = BASE
os.environ["E2B_SANDBOX_URL"] = GW
from e2b import Sandbox

sb = Sandbox.connect(sid, timeout=3600)
print("connected", sid)

probe = r"""
echo "== uname/host =="; uname -a; hostname; cat /etc/os-release | head -2
echo "== mount =="; findmnt -T /data/person-agent -o TARGET,SOURCE,FSTYPE,OPTIONS 2>/dev/null || mount | grep -E 'nfs|person-agent'
grep -E 'person-agent|nfs' /proc/mounts | head -5
echo "== df =="; df -hT /data/person-agent; ls -la /data/person-agent | head -20
echo "== cpu/mem =="; nproc; free -m | head -2
echo "== net =="; ip -br addr 2>/dev/null | head; cat /etc/resolv.conf | head -3
echo "== fio =="; which fio || echo NO_FIO; fio --version 2>/dev/null
echo "== pkg =="; which apt-get; ls /var/lib/apt/lists 2>/dev/null | head -3
echo "== internet =="; curl -s -o /dev/null -w 'mirrors.huaweicloud=%{http_code}\n' --max-time 5 https://mirrors.huaweicloud.com/ 2>&1; curl -s -o /dev/null -w 'deb.debian=%{http_code}\n' --max-time 5 http://deb.debian.org/ 2>&1
"""
r = sb.commands.run(probe, user="root", cwd="/root", timeout=60)
print("PROBE exit", r.exit_code)
print(r.stdout)
if r.stderr.strip():
    print("STDERR:", r.stderr[:1000])
json.dump({"sandbox_id": sid, "created_at": time.strftime("%Y-%m-%d %H:%M:%S"), "ref": REF, "sfs": SFS,
           "share_path": SHARE_PATH, "mount": MOUNT, "gw": GW}, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("SAVED", OUT)
