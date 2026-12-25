# -*- coding: utf-8 -*-
import json, os, sys, time
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
info = json.load(open("fio_sfs_sandbox_1225.json", encoding="utf-8"))
os.environ["E2B_API_URL"] = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
os.environ["E2B_SANDBOX_URL"] = info["gw"]
from e2b import Sandbox
sb = Sandbox.connect(info["sandbox_id"], timeout=3600)
cmd = r"""
echo "== link =="; cat /sys/class/net/eth0/mtu /sys/class/net/eth0/address /sys/class/net/eth0/speed /sys/class/net/eth0/operstate 2>&1
echo "== addr =="; hostname -I 2>/dev/null; cat /proc/net/fib_trie 2>/dev/null | grep -A1 'LOCAL' | head -20
echo "== route =="; cat /proc/net/route; cat /proc/net/arp
echo "== nfs tcp =="; cat /proc/net/tcp | awk 'NR==1 || $2 ~ /:0801$/ || $3 ~ /:0801$/ || $2 ~ /:0801/ || $3 ~ /:0801/' | head; echo "(port 2049 = 0801 hex)"
echo "== all tcp =="; cat /proc/net/tcp | head -8
echo "== mountstats raw =="; grep -E 'READ:|WRITE:|COMMIT:|GETATTR:|ACCESS:' /proc/self/mountstats | head -12
echo "== test write 8MiB direct =="; dd if=/dev/zero of=/data/person-agent/fio_bench_1225/raw_probe.bin bs=1M count=8 oflag=direct 2>&1 | tail -2
echo "== mountstats raw after write =="; grep -E 'READ:|WRITE:|COMMIT:|GETATTR:|ACCESS:' /proc/self/mountstats | head -12
echo "== tcp after =="; cat /proc/net/tcp | head -8
echo "== dd read back direct =="; dd if=/data/person-agent/fio_bench_1225/raw_probe.bin of=/dev/null bs=1M iflag=direct 2>&1 | tail -2
rm -f /data/person-agent/fio_bench_1225/raw_probe.bin
echo "== getent =="; getent hosts 23276952-f76e-11f1-b602-fa16520f410a.sfsturbo.internal | head -5
"""
r = sb.commands.run(cmd, user="root", cwd="/root", timeout=60)
print(r.stdout)
if r.stderr.strip(): print("STDERR", r.stderr[:500])
