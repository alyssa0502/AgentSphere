#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""anzhu 沙箱里应用相关的进程：完整命令行、父子关系、init 前后的变化、监听端口。

建 1 台（create 时挂 SFS Turbo，与 lifecycle-ops 同方式）→ 等 echo ok → 沙箱内打印进程表 / uvicorn·envd·init 的
cmdline·cwd·exe / uvicorn 环境变量名（只打名字，白名单键才打值）→ POST /internal/v1/runtime/init → 再打一遍进程表 +
codex 进程详情（线程数、RSS、子进程、环境变量名）+ 监听端口 → 销毁。不打印 Key / Token。

运行：cd /root/agentsphere && . ./env-anzhu.sh \
  && export E2B_SANDBOX_URL="https://${E2B_SANDBOX_URL#https://}" \
  && /opt/e2b-env/bin/python procs_full.py [--turbo-id-file turbo-id.txt] [--keep]"""
import argparse
import asyncio
import json
import os
import re
import time
import urllib.request

from e2b import AsyncSandbox

STORAGE_KEY = "agentsandbox.storage.sfs"      # 平台实测：create 时挂 SFS Turbo 的 metadata 键
MOUNT_DIR = "/data/person-agent"              # anzhu：启动命令里的 PERSON_AGENT_ROOT
SHARE_PATH = "/anzhu"                         # Turbo 里已建好的路径

PS = r"ps -eo pid,ppid,user,stat,etime,rss,args --sort=pid | grep -vE ' \[[^]]+\]$|bash -l -c|ps -eo|grep -vE'"

PROBE = r'''
p=$(pgrep -x python3.12 | head -1)
echo "### 1. 进程总表（init 前；内核线程与本探测命令自身已隐藏）"
''' + PS + r'''
echo "### 2. init / envd / uvicorn 的 exe、cwd、父进程、完整 cmdline"
for x in 1 $(pgrep -x envd) $p; do
  echo "-- pid $x  comm=$(cat /proc/$x/comm)  exe=$(readlink /proc/$x/exe)  cwd=$(readlink /proc/$x/cwd)  ppid=$(awk '/^PPid/{print $2}' /proc/$x/status)  threads=$(ls /proc/$x/task | wc -l)"
  echo "   cmdline: $(tr '\0' ' ' < /proc/$x/cmdline)"
done
echo "### 3. uvicorn($p) 环境变量名（只打名字；白名单键打值）"
tr '\0' '\n' < /proc/$p/environ | cut -d= -f1 | sort | tr '\n' ' '; echo
tr '\0' '\n' < /proc/$p/environ | grep -E '^(ANZHU_AGENT_PLATFORM_BASE_URL|PERSON_AGENT_[A-Z_]*|ANZHU_[A-Z_]*(MODEL|PROVIDER|URL|HOST|PORT|DIR|ROOT)|PWD|HOME|CODEX_HOME)=' | sed 's/^/   /'
echo "### 4. POST /internal/v1/runtime/init"
curl -s -m 120 -X POST -H 'Content-Type: application/json' -d '{"env":{}}' -o /tmp/init.body -w "init HTTP %{http_code} time_total=%{time_total}s\n" http://127.0.0.1:8080/internal/v1/runtime/init
head -c 300 /tmp/init.body; echo
sleep 5
echo "### 5. 进程总表（init 后 5s）"
''' + PS + r'''
echo "### 6. codex 进程详情"
for c in $(pgrep -x codex); do
  echo "-- codex pid=$c  ppid=$(awk '/^PPid/{print $2}' /proc/$c/status)  user=$(awk '/^Uid/{print $2}' /proc/$c/status)  threads=$(ls /proc/$c/task | wc -l)  rss_kb=$(awk '/^VmRSS/{print $2}' /proc/$c/status)  exe=$(readlink /proc/$c/exe)  cwd=$(readlink /proc/$c/cwd)"
  echo "   cmdline: $(tr '\0' ' ' < /proc/$c/cmdline)"
  echo "   env names: $(tr '\0' '\n' < /proc/$c/environ | cut -d= -f1 | sort | tr '\n' ' ')"
  echo "   children: $(ps -o pid=,args= --ppid $c | cut -c1-160 | tr '\n' ';')"
  echo "   fds: $(ls /proc/$c/fd | wc -l) 个；stdio → $(readlink /proc/$c/fd/0) / $(readlink /proc/$c/fd/1) / $(readlink /proc/$c/fd/2)"
done
echo "### 7. 监听 / 已建立 TCP（init 后；0A=LISTEN 01=ESTAB，inode→pid）"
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
            print('%s %s:%d -> %s:%d %s pid=%s' % ('tcp6' if v6 else 'tcp', conv(lh), int(lp, 16), conv(rh), int(rp, 16),
                                                  ST[f[3]], inodes.get(f[9], '?')))
PYEOF
echo "### 8. 应用目录里的启动脚本（镜像自带的入口，看它怎么拉 uvicorn）"
for f in /data/person-agent/start.sh /data/person-agent/run.sh /data/person-agent/entrypoint.sh /app/start.sh /start.sh /entrypoint.sh /usr/local/bin/start.sh; do
  [ -f "$f" ] && { echo "-- $f（含 KEY/TOKEN/SECRET/PASSWORD 的赋值已打码）"; sed -n '1,40p' "$f" | sed -E 's/((KEY|TOKEN|SECRET|PASSWORD|PASSWD)[A-Za-z_]*=)[^ ]*/\1***/Ig'; }
done
echo "-- /data/person-agent 顶层:"; ls /data/person-agent | head -30
echo "-- /data/person-agent/runtime-state 顶层:"; ls /data/person-agent/runtime-state 2>/dev/null | head -20; ls /data/person-agent/runtime-state/codex 2>/dev/null | head -20
echo "### 9. 应用代码里拉起 codex 的位置 / 本地回环监听（只看 app/*.py）"
grep -rn -E "codex_cli_bin|app-server|mcp-server|\"codex\"|'codex'" /data0/www/htdocs/code/app --include=*.py 2>/dev/null | head -14 | cut -c1-230
grep -rn -E "127\.0\.0\.1|localhost" /data0/www/htdocs/code/app --include=*.py 2>/dev/null | grep -v -E "8080|healthz|readyz" | head -12 | cut -c1-230
echo "### 10. codex 的子进程是否还在（init 后 ~20s）"
for c in $(pgrep -x codex); do ps -o pid,stat,etime,args --ppid $c | cut -c1-200; done
exit 0
'''


def file_value(path):
    with open(path, encoding="utf-8") as f:
        for ln in f:
            s = ln.strip()
            if s and not s.startswith("#"):
                return s
    raise SystemExit(f"{path!r} 里没有可用内容")


def template_start_cmd():
    """模板配置的启动命令（平台 API GET /templates/{id}，Key 只走请求头，不打印）。"""
    try:
        api = os.environ["E2B_API_URL"].rstrip("/")
        req = urllib.request.Request(f"{api}/templates/{os.environ['TEMPLATE_ID']}",
                                     headers={"X-API-Key": os.environ["E2B_API_KEY"]})
        with urllib.request.urlopen(req, timeout=15) as r:
            d = json.load(r)
        keys = ("startCmd", "readyCmd", "entrypoint", "name", "aliases")
        return {k: d.get(k) for k in keys if d.get(k) is not None}
    except Exception as e:  # noqa: BLE001
        return f"[FAILED] {type(e).__name__}: {str(e)[:200]}"


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--turbo-id-file", default="/root/agentsphere/turbo-id.txt")
    ap.add_argument("--keep", action="store_true", help="不销毁沙箱")
    a = ap.parse_args()
    tpl = os.environ["TEMPLATE_ID"]
    turbo = file_value(a.turbo_id_file)
    metadata = {STORAGE_KEY: json.dumps({"sfsTurboMounts": [{
        "sfsTurboId": turbo, "shareRoot": "/", "sharePath": SHARE_PATH, "mountDir": MOUNT_DIR,
        "readOnly": False, "withSessionCredential": False}]}, separators=(",", ":"))}
    print(f"TEMPLATE_ID = {tpl}")
    print("模板配置（平台 API）:", template_start_cmd())
    t0 = time.time()
    sb = await AsyncSandbox.create(template=tpl, timeout=300, metadata=metadata)
    print(f"\ncreated sandbox_id={sb.sandbox_id} create_call={time.time() - t0:.3f}s ttl=300s")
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
        r = await sb.commands.run(PROBE, user="root", cwd="/root", timeout=180)
        out = re.sub(r"(ark|sk)-[0-9A-Za-z-]{16,}", r"\1-***", r.stdout or "")     # codex 命令行里带模型 Key，打码后再打印
        print(out.rstrip())
        if r.stderr:
            print("[stderr] " + r.stderr.strip()[:800])
    finally:
        if a.keep:
            print(f"\nleft running: {sb.sandbox_id}")
        else:
            await sb.kill()
            print(f"\nkilled sandbox_id={sb.sandbox_id}  总耗时 {time.time() - t0:.1f}s")


if __name__ == "__main__":
    asyncio.run(main())
