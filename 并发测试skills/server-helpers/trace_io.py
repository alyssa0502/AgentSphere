#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""应用起来过程中读写了哪些文件：沙箱内 inotify 全盘监听（纯 python ctypes，无需 strace），分两阶段汇总。

阶段 A = 手动启动 uvicorn → /healthz 200；阶段 B = POST /internal/v1/runtime/init → /readyz 200（+5s）。
建 1 台（不挂载）→ 等 echo ok → 起 watcher → 跑两阶段 → 停 watcher → 汇总（写入集合 / 读取的非库文件 / 库文件按目录计数）
+ 结束时进程打开的文件 + find -newer 交叉核对 → 销毁。输出里 ark-/sk- 串打码。

运行：cd /root/agentsphere && . ./env-anzhu.sh && export E2B_SANDBOX_URL="https://${E2B_SANDBOX_URL#https://}" \
  && /opt/e2b-env/bin/python trace_io.py [--ref 模板ID:快照ID] [--keep]"""
import argparse
import asyncio
import os
import re
import time

from e2b import AsyncSandbox

PROBE = r'''
cat > /tmp/iow.py <<'PYEOF'
import ctypes, os, select, struct, sys, time
libc = ctypes.CDLL(None, use_errno=True)
fd = libc.inotify_init1(0x80000)                  # IN_CLOEXEC
if fd < 0:
    sys.exit("inotify_init1 failed errno=%d" % ctypes.get_errno())
EV = {0x1: "ACCESS", 0x2: "MODIFY", 0x4: "ATTRIB", 0x8: "CLOSE_WRITE", 0x20: "OPEN", 0x40: "MOVED_FROM",
      0x80: "MOVED_TO", 0x100: "CREATE", 0x200: "DELETE", 0x400: "DELETE_SELF", 0x800: "MOVE_SELF"}
MASK = 0x1 | 0x2 | 0x4 | 0x8 | 0x20 | 0x40 | 0x80 | 0x100 | 0x200 | 0x400 | 0x800
SKIP = ("/proc", "/sys", "/dev", "/run")
LOG = "/tmp/inotify.log"
log = open(LOG, "a", buffering=1)
paths = {}
watched = set()
def add(d):
    if d in watched:
        return 0
    wd = libc.inotify_add_watch(fd, d.encode(), MASK)
    if wd > 0:
        paths[wd] = d
        watched.add(d)
    return wd
prio = ["/data", "/data0", "/root", "/tmp", "/etc", "/var", "/home", "/opt", "/srv", "/mnt", "/media"]
roots = ["/"]                                  # 根目录本身也要 watch：/data 是启动过程中才在 / 下新建的
for d in os.listdir("/"):
    p = "/" + d
    if p in SKIP or os.path.islink(p) or not os.path.isdir(p):
        continue
    roots.append(p)
if os.path.isdir("/dev/shm"):
    roots.append("/dev/shm")
roots.sort(key=lambda p: (prio.index(p) if p in prio else 99, p))
# 启动过程中才新建的目录（/data/person-agent/…）要靠定时重扫补 watch，否则事件竞态漏掉；只重扫这些小树
RESCAN = ["/", "/data", "/root", "/tmp", "/etc", "/var/log", "/var/lib", "/var/cache", "/var/run", "/home", "/opt", "/srv",
          "/data0/www/htdocs/code/data", "/data0/www/htdocs/code/config", "/dev/shm"]
LIBP = ("/usr/", "/lib", "/bin/", "/sbin/")     # 系统库的 OPEN/ACCESS 太多，只在源头丢掉 ACCESS（保留 OPEN）
def walk(roots_, full):
    n = 0
    for r in roots_:
        if not os.path.isdir(r):
            continue
        for dp, dns, fns in os.walk(r):
            if dp in SKIP:
                dns[:] = []
                continue
            dns[:] = [x for x in dns if os.path.join(dp, x) not in SKIP and not os.path.islink(os.path.join(dp, x))]
            if add(dp) > 0:
                n += 1
            elif ctypes.get_errno() == 28:        # ENOSPC: watch 数到上限，放弃该子树
                log.write("WARN ENOSPC at %s after %d watches\n" % (dp, len(watched)))
                dns[:] = []
    return n
walk(roots, True)
log.write("READY watches=%d t=%.3f max_user_watches=%s\n" % (len(watched), time.time(), open("/proc/sys/fs/inotify/max_user_watches").read().strip()))
last_scan = time.time()
while True:
    r = select.select([fd], [], [], 0.1)
    if r[0]:
        data = os.read(fd, 1 << 18)
        now = time.time()
        i = 0
        while i < len(data):
            wd, mask, cookie, ln = struct.unpack_from("iIII", data, i)
            name = data[i + 16:i + 16 + ln].split(b"\0", 1)[0].decode("utf-8", "replace")
            i += 16 + ln
            d = paths.get(wd, "?")
            p = (d.rstrip("/") + "/" + name) if name else d
            isdir = bool(mask & 0x40000000)
            if mask & 0x8000:
                log.write("%.3f OVERFLOW ?\n" % now)
                continue
            evs = [v for k, v in EV.items() if mask & k]
            if isdir:
                evs.append("ISDIR")
            # 噪声在源头丢：目录被 opendir/readdir（重扫、快照 find 都会触发）；系统库文件只留 OPEN 不留 ACCESS
            onlyrd = set(evs) <= {"OPEN", "ACCESS", "ISDIR"}
            if onlyrd and isdir:
                pass
            elif "ACCESS" in evs and p.startswith(LIBP):
                evs = [e for e in evs if e != "ACCESS"]
                if evs:
                    log.write("%.3f %s %s\n" % (now, ",".join(evs), p))
            else:
                log.write("%.3f %s %s\n" % (now, ",".join(evs), p))
            if (mask & (0x100 | 0x80)) and isdir:
                walk([p], False)
    t_now = time.time()
    if t_now - last_scan > 0.3:
        if walk(RESCAN, False):
            log.write("RESCAN watches=%d t=%.3f\n" % (len(watched), time.time()))
        last_scan = time.time()
PYEOF
cat > /tmp/ioa.py <<'PYEOF'
import collections
def rd(p):
    try:
        return float(open(p).read().strip())
    except Exception:
        return None
A0, A1, B0, B1 = rd("/tmp/.tA0"), rd("/tmp/.tA1"), rd("/tmp/.tB0"), rd("/tmp/.tB1")
LIB = ("/usr/", "/lib", "/bin/", "/sbin/", "/etc/ssl", "/etc/ca-certificates", "/etc/nsswitch", "/etc/hosts",
       "/etc/resolv", "/etc/localtime", "/etc/timezone", "/etc/passwd", "/etc/group", "/etc/gai.conf",
       "/etc/services", "/etc/protocols", "/etc/mime.types", "/etc/ld.so", "/etc/python", "/etc/env")
W = ("CREATE", "MODIFY", "CLOSE_WRITE", "MOVED_FROM", "MOVED_TO", "DELETE", "DELETE_SELF", "MOVE_SELF", "ATTRIB")
def phase(t):
    if A0 and A1 and A0 <= t < A1:
        return "A"
    if B0 and B1 and B0 <= t < B1:
        return "B"
    return "pre" if (A0 and t < A0) else "post"
agg = collections.defaultdict(collections.Counter)
first = {}
pyc = collections.Counter()
n = 0
warns = []
for ln in open("/tmp/inotify.log", errors="replace"):
    f = ln.split(" ", 2)
    if len(f) < 3 or not f[0][:1].isdigit():
        warns.append(ln.strip())
        continue
    t = float(f[0])
    evs = f[1].split(",")
    p = f[2].rstrip("\n")
    if p.startswith(("/tmp/.", "/tmp/inotify", "/tmp/iow")) and not p.startswith("/tmp/.lifecycle_start"):
        continue
    if "__pycache__/" in p and not p.startswith("/data0/"):      # 系统库的 .pyc 太多，只按目录计数
        pyc[(phase(t), p.rsplit("/", 2)[0])] += 1
        continue
    n += 1
    k = (phase(t), p)
    agg[k].update(evs)
    first.setdefault(k, t)
print("events=%d  A=%.2fs  B=%.2fs" % (n, (A1 - A0) if A0 and A1 else 0, (B1 - B0) if B0 and B1 else 0))
for w in warns:
    print("watcher:", w)
def fmt(c):
    return " ".join("%s x%d" % (e, c[e]) for e in W + ("OPEN", "ACCESS", "ISDIR") if c.get(e))
for ph, base, title in (("A", A0, "阶段 A：手动启动 uvicorn -> /healthz 200"), ("B", B0, "阶段 B：POST init -> /readyz 200 (+5s)")):
    print("\n### " + title)
    tot = sum(v for (k, d), v in pyc.items() if k == ph)
    if tot:
        print("系统/库 .pyc 写入事件 %d 个，按目录：%s" % (tot, "；".join("%s(%d)" % (d, v) for (k, d), v in pyc.most_common(80) if k == ph)[:1200]))
    items = [(p, c, first[(ph, p)]) for (k, p), c in agg.items() if k == ph]
    wr = [(p, c, t) for p, c, t in items if any(c.get(e) for e in W)]
    rd_ = [(p, c, t) for p, c, t in items if (c.get("OPEN") or c.get("ACCESS")) and not any(c.get(e) for e in W)]
    lib = [(p, c, t) for p, c, t in rd_ if p.startswith(LIB)]
    app = [(p, c, t) for p, c, t in rd_ if not p.startswith(LIB)]
    bydir = collections.defaultdict(list)
    for p, c, t in wr:
        bydir[p.rsplit("/", 1)[0] or "/"].append((p, c, t))
    print("写入/创建/删除/改名的文件 %d 个，按目录：" % len(wr))
    for d, lst in sorted(bydir.items(), key=lambda kv: min(x[2] for x in kv[1])):
        lst.sort(key=lambda x: x[2])
        if len(lst) <= 6:
            for p, c, t in lst:
                print("  +%5.2fs  %-72s %s" % (t - base, p[:72], fmt(c)))
        else:
            print("  +%5.2fs  %s/  （%d 个，例：%s）" % (lst[0][2] - base, d, len(lst), ", ".join(x[0].rsplit("/", 1)[1][:28] for x in lst[:3])))
    print("读取/打开的非库文件 %d 个（库文件 /usr /lib /etc 等系统文件 %d 个未逐条列）：" % (len(app), len(lib)))
    for p, c, t in sorted(app, key=lambda x: x[2])[:90]:
        print("  +%5.2fs  %-72s %s" % (t - base, p[:72], fmt(c)))
    if len(app) > 90:
        print("  ... 还有 %d 个" % (len(app) - 90))
    top = collections.Counter(p.rsplit("/", 1)[0] for p, c, t in lib)
    print("系统/库文件读取按目录（前 8）：" + "；".join("%s(%d)" % (d, k) for d, k in top.most_common(8)))
PYEOF
cat > /tmp/iod.py <<'PYEOF'
import collections
def load(tag):
    d = {}
    for ln in open("/tmp/.snap." + tag):
        p, t, s = ln.rsplit(" ", 2)
        if p.startswith(("/tmp/.", "/tmp/inotify", "/tmp/iow")):
            continue
        d[p] = (float(t), int(s))
    return d
def ispyc(p):
    return "__pycache__/" in p or p.endswith(".pyc")
def diff(a, b, title):
    A, B = load(a), load(b)
    new = [p for p in B if p not in A]
    mod = [p for p in B if p in A and A[p] != B[p]]
    gone = [p for p in A if p not in B]
    print("\n### 快照 diff %s：新建 %d（%.1f MB），修改 %d，删除 %d" % (
        title, len(new), sum(B[p][1] for p in new) / 1048576.0, len(mod), len(gone)))
    pyc = [p for p in new if ispyc(p)]
    rest = [p for p in new if not ispyc(p)]
    if pyc:
        dirs = collections.Counter(p.rsplit("/", 2)[0] for p in pyc)
        print("  新建 .pyc %d 个：%s" % (len(pyc), "；".join("%s(%d)" % (d, k) for d, k in dirs.most_common(6))))
    g = collections.defaultdict(list)
    for p in rest:
        parts = p.split("/")
        g["/".join(parts[:9]) if len(parts) > 9 else p].append(p)
    for key, lst in sorted(g.items(), key=lambda kv: (-sum(B[p][1] for p in kv[1]), kv[0])):
        size = sum(B[p][1] for p in lst)
        if len(lst) <= 6:
            for p in sorted(lst):
                print("  新建 %-90s %8d B" % (p[:90], B[p][1]))
        else:
            print("  新建 %s/ …  共 %d 个文件 %.1f MB  例：%s" % (key, len(lst), size / 1048576.0,
                                                         ", ".join(p[len(key):][:40] for p in lst[:3])))
    for p in mod:
        print("  修改 %-90s %8d B（原 %d B）" % (p[:90], B[p][1], A[p][1]))
    for p in gone[:40]:
        print("  删除 %s" % p)
diff("A0", "A1", "阶段 A（启动 uvicorn -> healthz 200 +1s）")
diff("B0", "B1", "阶段 B（init -> readyz +5s）")
PYEOF
rm -f /tmp/inotify.log /tmp/.tA0 /tmp/.tA1 /tmp/.tB0 /tmp/.tB1 /tmp/.snap.*
setsid nohup python3 /tmp/iow.py > /tmp/iow.err 2>&1 < /dev/null &
for i in $(seq 1 150); do grep -q -E "READY|WARN" /tmp/inotify.log 2>/dev/null && break; sleep 0.2; done
head -3 /tmp/inotify.log; head -3 /tmp/iow.err
# 快照：非 /usr 的全部文件 (path mtime size)；在写阶段标记之前拍，快照自身的读事件落在阶段之间的空档里
snap() { find / -xdev \( -path /proc -o -path /sys -o -path /dev -o -path /run -o -path /usr -o -path /lib -o -path /bin -o -path /sbin \) -prune -o -type f -printf '%p %T@ %s\n' > /tmp/.snap.$1 2>/dev/null; }
now() { python3 -c 'import time; print("%.3f" % time.time())' > /tmp/.t$1; }
echo "### 阶段 A：手动启动 uvicorn -> /healthz 200"
snap A0; now A0
cat > /tmp/.lifecycle_start.sh <<'LC_START_EOF'
cd /data0/www/htdocs/code && export ANZHU_AGENT_PLATFORM_BASE_URL='http://test-i.agent.platform.homeowner.ttb.test.ke.com' ANZHU_USER_ID='2000000090132301' ENVTYPE='dev' LOG_CONSOLE_ENABLED='false' PERSON_AGENT_ROOT='/data/person-agent' PERSON_AGENT_USER_ID='2000000090132301' PYTHONUNBUFFERED='1'; exec python3.12 -u -m uvicorn app.main:app --host 0.0.0.0 --port 8080
LC_START_EOF
chmod +x /tmp/.lifecycle_start.sh; setsid nohup bash /tmp/.lifecycle_start.sh > /tmp/.lifecycle_start.log 2>&1 < /dev/null &
t0=$EPOCHREALTIME
for i in $(seq 1 300); do c=$(curl -s -o /dev/null -w "%{http_code}" -m 2 http://127.0.0.1:8080/healthz); [ "$c" = "200" ] && break; sleep 0.2; done
now A1
echo "healthz 200 after $(awk "BEGIN{printf \"%.2f\", $EPOCHREALTIME - $t0}")s (poll $i)"
sleep 1; snap A1; snap B0
echo "### 阶段 B：POST init -> /readyz 200 (+5s)"
now B0
curl -s -m 120 -X POST -H 'Content-Type: application/json' -d '{"env":{}}' -o /tmp/init.body -w "init HTTP %{http_code} time_total=%{time_total}s\n" http://127.0.0.1:8080/internal/v1/runtime/init
sleep 5
echo "readyz: $(curl -s -m 3 http://127.0.0.1:8080/readyz)"
now B1; snap B1
echo "### 结束时各进程打开的文件（去掉 pipe/socket/anon_inode/dev/null）"
for p in $(pgrep -x python3.12) $(pgrep -x codex) $(pgrep -x git); do
  grep -q uvicorn /proc/$p/cmdline 2>/dev/null || { [ "$(cat /proc/$p/comm)" != "python3.12" ] || continue; }
  echo "-- pid $p $(cat /proc/$p/comm):"; ls -l /proc/$p/fd 2>/dev/null | awk '{print $NF}' | grep -v -E '^(pipe|socket|anon_inode|/dev/null|/dev/pts)' | sort | uniq -c | sort -rn | head -20
done
pkill -f "^python3 /tmp/iow.py"; sleep 0.5
echo "### inotify 汇总"
python3 /tmp/ioa.py
echo "### 快照 diff（新建/修改/删除的文件，以阶段前后的全盘快照为准；.pyc 只计数）"
python3 /tmp/iod.py
echo "### 落盘体量（du -sb，字节）"
du -sb /data/person-agent/control /data/person-agent/runtime-state/codex /data/person-agent/runtime-state/codex/.tmp/plugins /data/person-agent/runtime-state/codex/tmp /data/person-agent/runtime-state/codex/skills /data0/www/htdocs/code/data /data0/www/htdocs/code/app 2>/dev/null | sort -rn
echo "### /data/person-agent 下的 sqlite / 日志 / 锁（大小）"
find /data/person-agent /data0/www/htdocs/code/data -type f \( -name '*.sqlite*' -o -name '*.log' -o -name '*.lock' -o -name '*.json' -o -name 'installation_id' \) -printf '%10s  %p\n' 2>/dev/null | sort -k2 | grep -v '/.tmp/plugins/' | head -40
echo "### codex 插件克隆目录下有哪些插件（一级目录 + 文件数）"
for d in /data/person-agent/runtime-state/codex/.tmp/plugins/plugins/*/; do echo "$(find "$d" -type f | wc -l) 个文件  $d"; done 2>/dev/null | sort -rn | head -30
ls -la /data/person-agent/runtime-state/codex/.tmp/ /data/person-agent/runtime-state/codex/skills/ /data/person-agent/runtime-state/codex/skills/.system 2>/dev/null | head -40
echo "### 进程表 / 监听端口（结束时）"
ps -eo pid,ppid,etime,rss,args --sort=pid | grep -vE ' \[[^]]+\]$|bash -l -c|ps -eo|grep -vE' | cut -c1-200
python3 - <<'PYEOF'
import os, socket
inodes = {}
for p in [x for x in os.listdir('/proc') if x.isdigit()]:
    fd = '/proc/' + p + '/fd'
    try:
        names = os.listdir(fd)
    except OSError:
        continue
    for f in names:
        try:
            t = os.readlink(fd + '/' + f)
        except OSError:
            continue
        if t.startswith('socket:['):
            inodes[t[8:-1]] = p
def ip4(h):
    return socket.inet_ntoa(bytes.fromhex(h)[::-1])
def ip6(h):
    b = bytes.fromhex(h)
    return socket.inet_ntop(socket.AF_INET6, b''.join(b[i:i + 4][::-1] for i in range(0, 16, 4)))
ST = {'0A': 'LISTEN', '01': 'ESTAB'}
for fn, v6 in (('/proc/net/tcp', False), ('/proc/net/tcp6', True)):
    try:
        lines = open(fn).read().splitlines()[1:]
    except OSError:
        continue
    for ln in lines:
        f = ln.split()
        lh, lp = f[1].split(':')
        rh, rp = f[2].split(':')
        conv = ip6 if v6 else ip4
        if f[3] in ST:
            print('%s %s:%d -> %s:%d %s pid=%s' % ('tcp6' if v6 else 'tcp', conv(lh), int(lp, 16), conv(rh), int(rp, 16), ST[f[3]], inodes.get(f[9], '?')))
PYEOF
echo "### END_SUMMARY"
cd /tmp && tar czf /tmp/trace.tgz inotify.log .snap.A0 .snap.A1 .snap.B0 .snap.B1 .tA0 .tA1 .tB0 .tB1 .lifecycle_start.log .lifecycle_start.sh init.body iow.py ioa.py iod.py 2>/dev/null; ls -la /tmp/trace.tgz
echo "### B64"
base64 -w0 /tmp/trace.tgz
echo
echo "### END"
exit 0
'''


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", default="", help="模板ID:快照ID；不填则用 env-anzhu.sh 的 TEMPLATE_ID")
    ap.add_argument("--keep", action="store_true", help="不销毁沙箱")
    ap.add_argument("--out", default="/root/agentsphere/io_trace", help="原始数据落盘目录（inotify 日志、快照、阶段标记打包成 trace.tgz）")
    a = ap.parse_args()
    ref = a.ref or os.environ["TEMPLATE_ID"]
    print(f"ref = {ref}")
    t0 = time.time()
    sb = await AsyncSandbox.create(template=ref, timeout=300)
    sid = sb.sandbox_id
    print(f"created sandbox_id={sid} create_call={time.time() - t0:.3f}s ttl=300s")
    try:
        for _ in range(60):
            try:
                r = await sb.commands.run("echo ok", user="root", cwd="/root", timeout=15)
                if (r.stdout or "").strip() == "ok":
                    break
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(0.2)
        print(f"echo ok at +{time.time() - t0:.3f}s\n")
        r = await sb.commands.run(PROBE, user="root", cwd="/root", timeout=240)
        raw = r.stdout or ""
        summary, _, b64 = raw.partition("### B64\n")
        b64 = b64.partition("### END")[0].strip()
        out = re.sub(r"(ark|sk)-[0-9A-Za-z-]{16,}", r"\1-***", summary)
        print(out.rstrip())
        if r.stderr:
            print("[stderr] " + r.stderr.strip()[:800])
        # 原始数据带出沙箱：base64 的 tgz → 服务器目录，供 io_report.py 出报告
        od = os.path.join(a.out, time.strftime("%Y%m%d_%H%M%S") + "_" + sid[:8])
        os.makedirs(od, exist_ok=True)
        with open(os.path.join(od, "summary.txt"), "w", encoding="utf-8") as f:
            f.write(f"ref={ref}\nsandbox_id={sid}\ncreate_call={t0 and time.time() - t0:.3f}\n\n" + out)
        if b64:
            import base64
            import tarfile
            blob = base64.b64decode(b64)
            tgz = os.path.join(od, "trace.tgz")
            with open(tgz, "wb") as f:
                f.write(blob)
            with tarfile.open(tgz) as tf:
                tf.extractall(od)
            print(f"\n原始数据 -> {od}/trace.tgz ({len(blob)} B) 已解包: " + ", ".join(sorted(os.listdir(od))))
        else:
            print("\n⚠ 没拿到 base64 数据块（输出被截断？），原始数据未带出")
    finally:
        if a.keep:
            print(f"\nleft running: {sb.sandbox_id}")
        else:
            await sb.kill()
            print(f"\nkilled sandbox_id={sb.sandbox_id}  总耗时 {time.time() - t0:.1f}s")


if __name__ == "__main__":
    asyncio.run(main())
