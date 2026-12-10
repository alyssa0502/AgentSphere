#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""codex 插件市场等外部依赖是从哪下的：clone 下来的 .git/config 远端、FETCH_HEAD、marketplace.json；沙箱能否直连外网；
代理相关环境变量；应用代码里 marketplace/plugins 的配置位置。建 1 台（不挂载）→ 手动拉起 uvicorn → init → 采集 → 销毁。
输出里 token 类字符串打码。

运行：cd /root/agentsphere && . ./env-anzhu.sh && export E2B_SANDBOX_URL="https://${E2B_SANDBOX_URL#https://}" \
  && /opt/e2b-env/bin/python net_check.py [--ref 模板ID:快照ID] [--keep]"""
import argparse
import asyncio
import os
import re
import time

from e2b import AsyncSandbox

PROBE = r'''
cat > /tmp/.lifecycle_start.sh <<'LC_START_EOF'
cd /data0/www/htdocs/code && export ANZHU_AGENT_PLATFORM_BASE_URL='http://test-i.agent.platform.homeowner.ttb.test.ke.com' ANZHU_USER_ID='2000000090132301' ENVTYPE='dev' LOG_CONSOLE_ENABLED='false' PERSON_AGENT_ROOT='/data/person-agent' PERSON_AGENT_USER_ID='2000000090132301' PYTHONUNBUFFERED='1'; exec python3.12 -u -m uvicorn app.main:app --host 0.0.0.0 --port 8080
LC_START_EOF
chmod +x /tmp/.lifecycle_start.sh; setsid nohup bash /tmp/.lifecycle_start.sh > /tmp/.lifecycle_start.log 2>&1 < /dev/null &
for i in $(seq 1 300); do c=$(curl -s -o /dev/null -w "%{http_code}" -m 2 http://127.0.0.1:8080/healthz); [ "$c" = "200" ] && break; sleep 0.2; done
echo "### 1. init 前的外网可达性（沙箱直连）"
for u in https://github.com https://api.github.com https://ark.cn-beijing.volces.com https://raw.githubusercontent.com https://gitee.com https://mirrors.aliyun.com; do
  printf "%-42s " "$u"; curl -sS -o /dev/null -m 8 -w "HTTP %{http_code} remote=%{remote_ip} dns=%{time_namelookup}s total=%{time_total}s" "$u" 2>&1 | head -c 200; echo
done
echo "-- DNS:"; cat /etc/resolv.conf | grep -v '^#' | head -5; getent hosts github.com | head -2
echo "-- 代理相关环境变量（init 前，uvicorn 进程 + 沙箱 root 环境）:"
p=$(pgrep -x python3.12 | head -1); tr '\0' '\n' < /proc/$p/environ | grep -iE '^(https?_proxy|no_proxy|all_proxy|GIT_[A-Z_]*|LANGFUSE_BASE_URL|ANZHU_AGENT_PLATFORM_BASE_URL)=' -i | sed -E 's#(://[^:/@]+):[^@/]+@#\1:***@#'
env | grep -iE '^(https?_proxy|no_proxy)=' | sed -E 's#(://[^:/@]+):[^@/]+@#\1:***@#'
echo "-- /etc/environment、git 全局配置里的代理:"; grep -iE 'proxy' /etc/environment /etc/profile.d/* /root/.bashrc /root/.gitconfig /etc/gitconfig 2>/dev/null | sed -E 's#(://[^:/@]+):[^@/]+@#\1:***@#' | head -5
t0=$EPOCHREALTIME
echo "### 2. POST init"
curl -s -m 120 -X POST -H 'Content-Type: application/json' -d '{"env":{}}' -o /tmp/init.body -w "init HTTP %{http_code} time_total=%{time_total}s\n" http://127.0.0.1:8080/internal/v1/runtime/init
C=/data/person-agent/runtime-state/codex
t1=$EPOCHREALTIME; seen=""; gitargs=""; cfgdone=0; done_at=""
for i in $(seq 1 120); do
  for g in $(ps -o args= -C git 2>/dev/null | cut -c1-300); do case "$gitargs" in *"|$g|"*) ;; *) gitargs="$gitargs|$g|";; esac; done
  for a in $(awk '$4=="01" && $3 ~ /:01BB$/ {split($3,x,":"); print x[1]}' /proc/net/tcp); do case " $seen " in *" $a "*) ;; *) seen="$seen $a";; esac; done
  if [ $cfgdone = 0 ]; then for f in $C/.tmp/plugins-clone-*/.git/config $C/.tmp/git-*/config; do [ -f "$f" ] && { echo "-- clone 开始时的 $f（+$(awk "BEGIN{printf \"%.1f\", $EPOCHREALTIME - $t1}")s）:"; cat "$f"; cfgdone=1; }; done; fi
  if [ -f $C/.tmp/plugins/.agents/plugins/marketplace.json ]; then done_at="+$(awk "BEGIN{printf \"%.1f\", $EPOCHREALTIME - $t1}")s"; break; fi
  sleep 0.5
done
echo "插件市场 clone 完成时刻（init 返回后）: ${done_at:-60s 内未完成}；此刻 git 进程: $(pgrep -x git | tr '\n' ' ')"
echo "-- clone 期间 git 进程出现过的命令行:"; echo "$gitargs" | tr '|' '\n' | grep -v '^$' | sort -u | cut -c1-300
echo "-- clone 期间出现过的 443 外连对端:"; [ -n "$seen" ] && python3 -c "import socket,sys; print(' '.join(socket.inet_ntoa(bytes.fromhex(h)[::-1]) for h in sys.argv[1:]))" $seen || echo "(无)"
echo "-- 临时 clone 目录的 FETCH_HEAD / config:"; cat $C/.tmp/plugins-clone-*/.git/FETCH_HEAD $C/.tmp/plugins-clone-*/.git/config $C/.tmp/git-*/config 2>/dev/null | head -12
ls -la $C/.tmp/ 2>/dev/null; ls $C/.tmp/plugins-clone-*/ 2>/dev/null | head; du -sh $C/.tmp/plugins-clone-* 2>/dev/null
echo "### 3. 插件市场 clone 的来源"
echo "-- .git/config:"; cat $C/.tmp/plugins/.git/config 2>/dev/null
echo "-- FETCH_HEAD:"; cat $C/.tmp/plugins/.git/FETCH_HEAD 2>/dev/null
echo "-- shallow / HEAD:"; cat $C/.tmp/plugins/.git/shallow $C/.tmp/plugins/.git/HEAD 2>/dev/null
echo "-- plugins.sha:"; cat $C/.tmp/plugins.sha 2>/dev/null; echo
echo "-- logs/HEAD:"; cat $C/.tmp/plugins/.git/logs/HEAD 2>/dev/null
echo "-- marketplace.json 头部:"; head -c 600 $C/.tmp/plugins/.agents/plugins/marketplace.json 2>/dev/null; echo
echo "-- 插件数 / 体积:"; ls $C/.tmp/plugins/plugins | wc -l; du -sh $C/.tmp/plugins 2>/dev/null
echo "### 4. codex 进程环境里的外网端点（打码）"
for c in $(pgrep -x codex); do tr '\0' '\n' < /proc/$c/environ | grep -iE '^(https?_proxy|no_proxy|LANGFUSE_BASE_URL|ANZHU_AGENT_PLATFORM_BASE_URL|ARK_BASE_URL|OPENAI_BASE_URL)=' -i | sed -E 's#(://[^:/@]+):[^@/]+@#\1:***@#'; done
tr '\0' ' ' < /proc/$(pgrep -x codex | head -1)/cmdline | grep -oE "(base_url|endpoint)='?\"?[^'\"]+" | head -5
echo "### 5. 应用代码里 marketplace / plugins / 外部地址的配置位置"
grep -rn -iE "marketplace|curated|plugins" /data0/www/htdocs/code/app/adapters/codex/*.py /data0/www/htdocs/code/config/codex/*.json 2>/dev/null | grep -v -E "^\s*#" | head -12 | cut -c1-220
grep -rn -oE "https?://[A-Za-z0-9./_-]+" /data0/www/htdocs/code/app/adapters/codex/engine.py /data0/www/htdocs/code/app/platform_env.py /data0/www/htdocs/code/config/codex/*.json 2>/dev/null | sort -u | head -20
echo "### 6. init 期间的外连（established，init 后立刻看可能已关；再看 conntrack 不一定有）"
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
ST = {'01': 'ESTAB', '02': 'SYN_SENT', '08': 'CLOSE_WAIT'}
for ln in open('/proc/net/tcp').read().splitlines()[1:]:
    f = ln.split(); lh, lp = f[1].split(':'); rh, rp = f[2].split(':')
    if f[3] in ST and not (rh.startswith('7F0000') or rh.startswith('A9FE0101')):
        print('tcp %s:%d -> %s:%d %s pid=%s' % (ip4(lh), int(lp, 16), ip4(rh), int(rp, 16), ST[f[3]], inodes.get(f[9], '?')))
PYEOF
exit 0
'''


def mask(s):
    s = re.sub(r"(ark|sk|ghp|github_pat|xox[bp])[-_][0-9A-Za-z_-]{8,}", r"\1-***", s)
    return re.sub(r"(Bearer\s+)[0-9A-Za-z._-]{12,}", r"\1***", s)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", default="", help="模板ID:快照ID；不填则用 env-anzhu.sh 的 TEMPLATE_ID")
    ap.add_argument("--keep", action="store_true", help="不销毁沙箱")
    a = ap.parse_args()
    ref = a.ref or os.environ["TEMPLATE_ID"]
    print(f"ref = {ref}")
    t0 = time.time()
    sb = await AsyncSandbox.create(template=ref, timeout=300)
    print(f"created sandbox_id={sb.sandbox_id} create_call={time.time() - t0:.3f}s ttl=300s")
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
        print(mask(r.stdout or "").rstrip())
        if r.stderr:
            print("[stderr] " + mask(r.stderr.strip()[:800]))
    finally:
        if a.keep:
            print(f"\nleft running: {sb.sandbox_id}")
        else:
            await sb.kill()
            print(f"\nkilled sandbox_id={sb.sandbox_id}  总耗时 {time.time() - t0:.1f}s")


if __name__ == "__main__":
    asyncio.run(main())
