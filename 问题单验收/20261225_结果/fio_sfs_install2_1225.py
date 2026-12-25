# -*- coding: utf-8 -*-
import json, os, sys, time
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
info = json.load(open("fio_sfs_sandbox_1225.json", encoding="utf-8"))
os.environ["E2B_API_URL"] = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
os.environ["E2B_SANDBOX_URL"] = info["gw"]
from e2b import Sandbox
sb = Sandbox.connect(info["sandbox_id"], timeout=3600)
cmd = r"""
pkill -9 -x apt-get 2>/dev/null; pkill -9 -x http 2>/dev/null; pkill -9 -x dpkg 2>/dev/null; sleep 1
ps aux | grep -E 'apt-get|methods/http' | grep -v grep | head -3
sed -i 's|http://deb.debian.org/debian|https://mirrors.huaweicloud.com/debian|g; s|http://deb.debian.org/debian-security|https://mirrors.huaweicloud.com/debian-security|g' /etc/apt/sources.list.d/debian.sources
grep URIs /etc/apt/sources.list.d/debian.sources
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq 2>&1 | tail -3
apt-get install -y -qq --no-install-recommends fio 2>&1 | tail -5
echo EXIT=$?
which fio && fio --version
"""
t0 = time.time()
r = sb.commands.run(cmd, user="root", cwd="/root", timeout=240)
print(f"install {time.time()-t0:.1f}s exit={r.exit_code}")
print(r.stdout[-2000:])
if r.stderr.strip(): print("STDERR:", r.stderr[-1000:])
