# -*- coding: utf-8 -*-
import json, os, re, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
info = json.load(open("fio_sfs_sandbox_1225.json", encoding="utf-8"))
os.environ["E2B_API_URL"] = "https://agentsandbox.cn-north-4.myhuaweicloud.com"
os.environ["E2B_SANDBOX_URL"] = info["gw"]
from e2b import Sandbox
sb = Sandbox.connect(info["sandbox_id"], timeout=3600)
def ms():
    r = sb.commands.run("grep -E '^\\s+(READ|WRITE|COMMIT|GETATTR|OPEN|CLOSE|SETATTR):' /proc/self/mountstats", user="root", cwd="/root", timeout=20)
    out = {}
    for line in r.stdout.splitlines():
        m = re.match(r"\s+([A-Z_]+):\s+(.*)", line)
        if m: out[m.group(1)] = [int(x) for x in m.group(2).split()]
    return out
def diff(a, b):
    for op in b:
        if op in a:
            d = [y - x for x, y in zip(a[op], b[op])]
            if any(d): print(f"  {op}: {d}")
        else:
            print(f"  {op}: {b[op]}")
F = "/data/person-agent/fio_bench_1225/ms_probe.bin"
print("== dd write 8MiB direct bs=1M ==")
a = ms()
sb.commands.run(f"dd if=/dev/zero of={F} bs=1M count=8 oflag=direct 2>&1 | tail -1", user="root", cwd="/root", timeout=60)
b = ms(); diff(a, b); print("  raw WRITE:", b.get("WRITE"))
print("== dd read 8MiB direct bs=1M ==")
a = ms()
sb.commands.run(f"dd if={F} of=/dev/null bs=1M iflag=direct 2>&1 | tail -1", user="root", cwd="/root", timeout=60)
b = ms(); diff(a, b); print("  raw READ:", b.get("READ"))
print("== dd write 4MiB buffered (no direct) ==")
a = ms()
sb.commands.run(f"dd if=/dev/zero of={F} bs=1M count=4 conv=fsync 2>&1 | tail -1", user="root", cwd="/root", timeout=60)
b = ms(); diff(a, b)
sb.commands.run(f"rm -f {F}", user="root", cwd="/root", timeout=20)
