#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""沙箱拉起到应用就绪：读写操作报告。

输入：trace_io.py 带出沙箱的原始数据目录（inotify.log 全盘监听日志、.snap.A0/A1/B0/B1 四个时点的全盘快照、
.tA0/.tA1/.tB0/.tB1 阶段标记、summary.txt）；可选 lifecycle-ops 单台计时 CSV（create/echo/启动/init/pause/connect/kill 各段）。
输出：Excel（全部文件清单 + 汇总）+ Word（叙述 + 汇总表；没有 python-docx 时出 Markdown）。

运行：cd /root/agentsphere && /opt/e2b-env/bin/python io_report.py <原始数据目录> \
        [--lifecycle-csv lifecycle-ops/lifecycle_ops_20261128_220623_phase.csv] [--out-dir /root/agentsphere/io_trace]"""
import argparse
import collections
import csv
import io
import os
import re
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

LIBP = ("/usr/", "/lib", "/bin/", "/sbin/")
W_EV = ("CREATE", "MODIFY", "CLOSE_WRITE", "MOVED_FROM", "MOVED_TO", "DELETE", "DELETE_SELF", "MOVE_SELF", "ATTRIB")
R_EV = ("OPEN", "ACCESS")
PROBE_PREFIX = ("/tmp/.t", "/tmp/.snap", "/tmp/inotify", "/tmp/iow", "/tmp/init.body", "/tmp/trace.tgz")


def classify(p):
    if "__pycache__/" in p or p.endswith(".pyc"):
        return "字节码缓存(.pyc)"
    if p.startswith("/data/person-agent/runtime-state/codex/.tmp/plugins"):
        return "codex 插件市场(git clone)"
    if p.startswith("/data/person-agent/runtime-state/codex/skills"):
        return "codex 系统技能"
    if p.startswith("/data/person-agent/runtime-state/codex/"):
        return "codex 状态(sqlite/auth/锁)"
    if p.startswith("/data/person-agent/control"):
        return "应用控制库(sqlite)"
    if p.startswith("/data0/www/htdocs/code/data/logs"):
        return "应用日志"
    if p.startswith("/data0/www/htdocs/code/config"):
        return "应用配置"
    if p.startswith("/data0/www/htdocs/code/app"):
        return "应用代码"
    if p.startswith("/data0/www/htdocs/code"):
        return "应用目录"
    if p.startswith("/tmp/.lifecycle_start"):
        return "探测:启动脚本/uvicorn stdout"
    if p.startswith("/tmp"):
        return "临时文件(/tmp)"
    if p.startswith("/etc"):
        return "系统配置(/etc)"
    if p.startswith("/usr/") or p.startswith("/lib"):
        return "系统/库"
    return "其他"


def rd(d, name):
    p = os.path.join(d, name)
    try:
        return float(open(p).read().strip())
    except Exception:
        return None


def load_snap(d, tag):
    out = {}
    with open(os.path.join(d, ".snap." + tag), encoding="utf-8", errors="replace") as f:
        for ln in f:
            try:
                p, t, s = ln.rsplit(" ", 2)
            except ValueError:
                continue
            if p.startswith(PROBE_PREFIX):
                continue
            out[p] = (float(t), int(s))
    return out


def load_inotify(d):
    evs = []
    with open(os.path.join(d, "inotify.log"), encoding="utf-8", errors="replace") as f:
        for ln in f:
            f0 = ln.split(" ", 2)
            if len(f0) < 3 or not f0[0][:1].isdigit():
                continue
            t = float(f0[0])
            kinds = f0[1].split(",")
            p = f0[2].rstrip("\n")
            if p.startswith(PROBE_PREFIX) or p == "?" or "OVERFLOW" in f0[1]:
                continue
            evs.append((t, p, set(k for k in kinds if k != "ISDIR"), "ISDIR" in kinds))
    return evs


def phase_of(t, A0, A1, B0, B1):
    if A0 and A1 and A0 <= t < A1:
        return "A"
    if B0 and B1 and B0 <= t < B1:
        return "B"
    return "C"


def fmt_counter(c, keys):
    return " ".join("%s×%d" % (k, c[k]) for k in keys if c.get(k))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("--lifecycle-csv", default="")
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--title", default="沙箱拉起到应用就绪：读写操作报告")
    a = ap.parse_args()
    d = a.src
    out_dir = a.out_dir or d
    os.makedirs(out_dir, exist_ok=True)
    A0, A1, B0, B1 = rd(d, ".tA0"), rd(d, ".tA1"), rd(d, ".tB0"), rd(d, ".tB1")
    meta = {}
    for ln in open(os.path.join(d, "summary.txt"), encoding="utf-8"):
        if "=" in ln and not ln.startswith("#"):
            k, _, v = ln.partition("=")
            if k.strip() in ("ref", "sandbox_id"):
                meta[k.strip()] = v.strip()
    sA0, sA1, sB0, sB1 = load_snap(d, "A0"), load_snap(d, "A1"), load_snap(d, "B0"), load_snap(d, "B1")
    evs = load_inotify(d)

    # ── 写入：快照 diff（权威：文件最终是否存在 / 大小）∪ inotify 写事件（瞬时文件、事件次数）──
    writes = {}      # (ph, path) -> row dict
    def wrow(ph, p):
        return writes.setdefault((ph, p), {"ph": ph, "path": p, "snap": "", "size": "", "size0": "", "ev": collections.Counter(),
                                           "t_first": None, "t_last": None, "isdir": False})
    for ph, S0, S1 in (("A", sA0, sA1), ("B", sB0, sB1)):
        for p in S1:
            if p not in S0:
                r = wrow(ph, p); r["snap"] = "新建"; r["size"] = S1[p][1]
            elif S0[p] != S1[p]:
                r = wrow(ph, p); r["snap"] = "修改"; r["size"] = S1[p][1]; r["size0"] = S0[p][1]
        for p in S0:
            if p not in S1:
                r = wrow(ph, p); r["snap"] = "删除"; r["size"] = S0[p][1]
    reads = {}       # (ph, path) -> row
    lib_reads = collections.Counter()
    lib_reads_ph = collections.Counter()
    for t, p, kinds, isdir in evs:
        ph = phase_of(t, A0, A1, B0, B1)
        if ph == "C":
            continue
        wk = kinds & set(W_EV)
        if wk and not (isdir and wk <= {"ATTRIB"}):
            r = wrow(ph, p); r["ev"].update(kinds); r["isdir"] |= isdir
            r["t_first"] = t if r["t_first"] is None else min(r["t_first"], t)
            r["t_last"] = t if r["t_last"] is None else max(r["t_last"], t)
        rk = kinds & set(R_EV)
        if rk and not isdir:
            if p.startswith(LIBP):
                lib_reads[(ph, p.rsplit("/", 1)[0])] += 1
                lib_reads_ph[ph] += 1
            else:
                r = reads.setdefault((ph, p), {"ph": ph, "path": p, "ev": collections.Counter(), "t_first": t, "t_last": t})
                r["ev"].update(kinds); r["t_first"] = min(r["t_first"], t); r["t_last"] = max(r["t_last"], t)
    base = {"A": A0, "B": B0}
    for r in writes.values():
        r["cls"] = classify(r["path"])
        if r["snap"]:
            r["op"] = r["snap"]
        elif r["isdir"]:
            r["op"] = "新建目录"
        elif r["path"].startswith(LIBP):
            r["op"] = "新建(快照未覆盖/usr)"          # 快照只拍非 /usr 的文件；系统库的 .pyc 以 inotify 的 CREATE 为准
        else:
            r["op"] = "瞬时(已删除/改名)"
    for r in reads.values():
        r["cls"] = classify(r["path"])

    # ── 汇总 ──
    def cat_table(ph):
        c = collections.OrderedDict()
        for r in writes.values():
            if r["ph"] != ph:
                continue
            k = (r["cls"], r["op"])
            cc = c.setdefault(k, [0, 0])
            cc[0] += 1
            cc[1] += int(r["size"]) if isinstance(r["size"], int) and r["op"] != "删除" else 0
        return c
    catA, catB = cat_table("A"), cat_table("B")
    plugin_dirs = collections.OrderedDict()
    for r in writes.values():
        if r["ph"] == "B" and r["cls"] == "codex 插件市场(git clone)" and r["op"] == "新建":
            parts = r["path"].split("/")
            if len(parts) > 9 and parts[7] == "plugins":       # /data/person-agent/runtime-state/codex/.tmp/plugins/plugins/<name>/…
                k = parts[8]
                cc = plugin_dirs.setdefault(k, [0, 0]); cc[0] += 1; cc[1] += int(r["size"] or 0)

    # lifecycle-ops 单台计时
    lc = collections.OrderedDict()
    if a.lifecycle_csv and os.path.exists(a.lifecycle_csv):
        with open(a.lifecycle_csv, encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                if row["status"] == "ok":
                    lc[row["op"]] = (float(row["issue_ts"]), float(row["ret_ts"]), row["detail"])
        for first, end, key in (("create", "start", "create→应用启动"), ("create", "ready", "create→业务就绪"),
                                ("connect", "resume_ready", "connect→业务就绪")):
            if first in lc and end in lc:
                lc[key] = (lc[first][0], lc[end][1], "")
    LC_NAME = {"create": "create", "echo": "echo ok（沙箱可执行命令）", "start": "应用启动（手动拉起 uvicorn → /healthz 200）",
               "ready": "业务就绪（init → /readyz 200）", "pause": "pause", "connect": "connect",
               "resume_echo": "恢复后 echo ok", "resume_ready": "恢复后就绪（/readyz 首探）", "kill": "kill",
               "create→应用启动": "create→应用启动", "create→业务就绪": "create→业务就绪", "connect→业务就绪": "connect→业务就绪"}
    ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(A0))
    durA = (A1 - A0) if A0 and A1 else 0
    durB = (B1 - B0) if B0 and B1 else 0
    nA_pyc = sum(1 for r in writes.values() if r["ph"] == "A" and r["cls"] == "字节码缓存(.pyc)")
    nA_app = sum(1 for r in writes.values() if r["ph"] == "A" and r["cls"] not in ("字节码缓存(.pyc)", "探测:启动脚本/uvicorn stdout")
                 and not r["isdir"])
    nB = sum(1 for r in writes.values() if r["ph"] == "B")
    szB = sum(int(r["size"] or 0) for r in writes.values() if r["ph"] == "B" and r["op"] == "新建") / 1048576.0
    rdA = [r for r in reads.values() if r["ph"] == "A"]
    rdB = [r for r in reads.values() if r["ph"] == "B"]
    libA = sum(v for (ph, _), v in lib_reads.items() if ph == "A")
    libB = sum(v for (ph, _), v in lib_reads.items() if ph == "B")

    # ── 结论 ──
    conclusions = [
        f"阶段 A（手动启动 uvicorn → /healthz 200，本次 {durA:.1f}s；lifecycle-ops 单台计时 {lc.get('start', (0, 0, ''))[1] - lc.get('start', (0, 0, ''))[0] if 'start' in lc else 4.46:.3f}s）：读应用代码 app/**/*.py 约 50 个 + 配置 config/profile.example.json、config/a2ui/*.json 4 个，"
        f"系统/库文件约 {libA} 次打开；写 {nA_pyc} 个 .pyc（镜像没预编译字节码，首次 import 现写，每个先写 .pyc.<pid> 再 rename）+ {nA_app} 个应用数据文件（data/logs/app_info.log、app_error.log；/data/person-agent/control/state.sqlite(+wal/shm)、owner.lock）。"
        "冷启动时间的大头就是这上千次 pyc 写盘 + 几千个库文件读取——镜像构建时 python3.12 -m compileall 预编译可明显缩短。",
        f"阶段 B（POST /internal/v1/runtime/init → /readyz 200，本次 {durB:.1f}s；lifecycle-ops 单台计时 {lc.get('ready', (0, 0, ''))[1] - lc.get('ready', (0, 0, ''))[0] if 'ready' in lc else 11.77:.3f}s）：新建 {nB} 个文件约 {szB:.1f} MB，几乎全是 codex 初始化 CODEX_HOME=/data/person-agent/runtime-state/codex："
        "5 个 sqlite（state_5 的 WAL 2.1MB、logs_2、memories_1、goals_1、queue_1 各带 -shm）、auth.json（含 Key）、installation_id、tmp/arg0-linux/*/.lock；"
        f"系统技能 skills/.system/{{imagegen,openai-docs,skill-creator,skill-installer,review-agent}}；插件市场 git clone（.tmp/plugins-clone-* → 改名 .tmp/plugins：.git/objects/pack 26MB + index 845KB + 约 {len(plugin_dirs)} 个插件目录）。"
        "读取：config/a2ui/*.json、/etc/host.conf；系统侧 /usr/share/ca-certificates/mozilla 148 个（HTTP 客户端加载信任链去拉平台 /pa/config）、/usr/lib/x86_64-linux-gnu/*.so 35 个、git 模板/hooks。",
        "时间线：codex 子进程 init 后 ~0.7s 起来；插件 clone 在 init 后 +3s 开始、+7~8s 写完，与 init 并行；init 返回（~11.9s）主要在等应用去 ANZHU_AGENT_PLATFORM_BASE_URL 同步 /pa/config 的超时（沙箱访问不到该平台域名，代码写死 timeout=10）。",
        "对压测/生产的影响：不挂载时以上全部落沙箱本地盘；挂 SFS Turbo 时 CODEX_HOME 在 NFS 上，这 85MB/5500 个文件（26MB pack + 几千个小文件）全走 NFS——之前实测 git 子进程 D 状态 6~11s、init 慢 3~5s。"
        "建议：① 镜像预编译 .pyc；② 把插件市场与系统技能预置进镜像/模板（或关闭 codex 插件同步）；③ CODEX_HOME 放本地盘而不是 Turbo 共享目录（也避免多台共享同一 runtime-state）；④ init 的平台配置同步在生产环境可达时应在 1~2s 量级。",
        "安全提醒：codex 命令行与 CODEX_HOME/auth.json 里带模型 provider 的 Key，沙箱内 ps / cat 可见。",
        "外部依赖（11-28 用 net_check.py 实测）：插件市场是 codex 从**外网 GitHub** 下的——`https://github.com/openai/plugins.git`（marketplace 名 openai-curated / Codex official）：先 `git ls-remote`，再 `git fetch --depth=1 --no-tags` 固定 commit（记在 .tmp/plugins.sha，本次 981b02c0…）+ `git reset --hard refs/codex/curated-sync`，然后把 plugins-clone-* 改名 .tmp/plugins；62 个插件目录、磁盘 105MB。沙箱直连外网、无代理（DNS 169.254.169.253），clone 期间 443 对端为 GitHub IP 20.6.7.17 / 20.247.166.64。但 GitHub 从沙箱出去很不稳定：四次实测分别约 5s 完成、SYN_SENT 卡住、60s 未完成、9.2s 完成；github.com / raw.githubusercontent.com 有时 8s 超时。/readyz 不等 clone（init 照常 ~11.7s 返回）。其他外联：ark.cn-beijing.volces.com（模型 API，可达）、agent-otel.ke.com:4318（LANGFUSE/OTEL，内网，SYN_SENT 不通）、test-i.agent.platform.homeowner.ttb.test.ke.com（平台 /pa/config，不通→10s 超时）、169.254.169.254（云元数据）。放量提示：4000 台 × ~82MB ≈ 328GB 从 GitHub 拉，既慢又可能被限流；生产环境若无外网，clone 会失败或卡住（对功能的影响未验证）——应预置到镜像或关闭 codex 插件同步。",
    ]

    # ── Excel ──
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    F_HEAD = Font(bold=True, color="FFFFFF"); FILL_HEAD = PatternFill("solid", fgColor="305496")
    FILL_KEY = PatternFill("solid", fgColor="DDEBF7"); FILL_BAD = PatternFill("solid", fgColor="FCE4D6")
    F_TXT = Font(name="Microsoft YaHei", size=10); F_TXT_B = Font(name="Microsoft YaHei", size=10, bold=True)
    F_TITLE = Font(name="Microsoft YaHei", size=14, bold=True); F_H = Font(name="Microsoft YaHei", size=11, bold=True, color="1F4E79")
    thin = Side(style="thin", color="BFBFBF"); BORDER = Border(left=thin, right=thin, top=thin, bottom=thin)
    WRAP = Alignment(wrap_text=True, vertical="top")
    wb = openpyxl.Workbook()
    def sheet(name, headers, rows, widths, fill_key_cols=()):
        ws = wb.create_sheet(name)
        ws.sheet_view.showGridLines = False
        for c, h in enumerate(headers, 1):
            cell = ws.cell(1, c, h); cell.font = F_HEAD; cell.fill = FILL_KEY if c in fill_key_cols else FILL_HEAD
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True); cell.border = BORDER
        ws.row_dimensions[1].height = 30
        for i, row in enumerate(rows, 2):
            for c, v in enumerate(row, 1):
                cell = ws.cell(i, c, v); cell.font = F_TXT; cell.border = BORDER
                cell.alignment = Alignment(vertical="top", wrap_text=isinstance(v, str) and len(v) > 40,
                                           horizontal="left" if isinstance(v, str) else "right")
            if i % 2 == 0:
                for c in range(1, len(headers) + 1):
                    ws.cell(i, c).fill = PatternFill("solid", fgColor="F2F2F2")
        for c, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(c)].width = w
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(rows) + 1}"
        return ws
    wb.remove(wb.active)

    # 1 总览
    ov = [
        ("报告", a.title), ("生成时间", time.strftime("%Y-%m-%d %H:%M:%S")),
        ("被测对象", f"anzhu 新模板 4cf9a1c4 / 快照 777e36b5（{meta.get('ref', '')}），create 不挂载 SFS Turbo；模板不带启动命令，由脚本 start_cmd 在沙箱内后台拉起 uvicorn"),
        ("沙箱", meta.get("sandbox_id", "")), ("采集时间", ts + "（服务器本地时间）"),
        ("方法", "沙箱内 inotify 全盘监听（纯 python ctypes，watch ~4000→8900 个目录，系统库文件只记 OPEN）+ 阶段前后全盘快照（find -printf path mtime size）diff；写入以快照为准（文件最终存在/大小），inotify 补瞬时文件与事件次数；读取来自 inotify OPEN/ACCESS。"),
        ("阶段 A", f"手动启动 uvicorn → /healthz 200：{durA:.2f}s（含监听开销；lifecycle-ops 单台计时为 {(lc['start'][1] - lc['start'][0]) if 'start' in lc else 4.463:.3f}s）"),
        ("阶段 B", f"POST /internal/v1/runtime/init → /readyz 200 后再观察 5s：{durB:.2f}s（lifecycle-ops 单台业务就绪 {(lc['ready'][1] - lc['ready'][0]) if 'ready' in lc else 11.772:.3f}s）"),
        ("阶段 A 写入", f"{nA_pyc} 个 .pyc（系统/库 + 应用代码字节码缓存）+ {nA_app} 个应用数据文件"),
        ("阶段 A 读取", f"非系统库文件 {len(rdA)} 个；系统/库文件打开 {libA} 次"),
        ("阶段 B 写入", f"{nB} 个文件（快照新建 {sum(1 for r in writes.values() if r['ph'] == 'B' and r['op'] == '新建')} 个，{szB:.1f} MB）"),
        ("阶段 B 读取", f"非系统库文件 {len(rdB)} 个；系统/库文件打开 {libB} 次"),
        ("外部依赖", "插件市场 82MB 是 codex 从外网 GitHub 下的（https://github.com/openai/plugins.git，shallow fetch 固定 commit + reset --hard refs/codex/curated-sync）；沙箱直连无代理，但 GitHub 很不稳定（5s / 卡住 / 60s 未完成 / 9.2s）；/readyz 不等它。详见第 4 节。"),
    ]
    ws = wb.create_sheet("总览")
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 16; ws.column_dimensions["B"].width = 140
    ws["A1"] = a.title; ws["A1"].font = F_TITLE
    r = 3
    for k, v in ov:
        ws.cell(r, 1, k).font = F_TXT_B; ws.cell(r, 1).fill = FILL_KEY; ws.cell(r, 1).alignment = WRAP; ws.cell(r, 1).border = BORDER
        c = ws.cell(r, 2, v); c.font = F_TXT; c.alignment = WRAP; c.border = BORDER
        ws.row_dimensions[r].height = 15 * max(1, len(v) // 100 + 1)
        r += 1
    r += 1
    ws.cell(r, 1, "lifecycle-ops 单台计时（create → 业务就绪 → pause → connect → kill）").font = F_H; r += 1
    hdr = ["阶段", "下发/起点时刻", "返回/终点时刻", "耗时(s)", "detail"]
    for c, h in enumerate(hdr, 1):
        cell = ws.cell(r, c, h); cell.font = F_HEAD; cell.fill = FILL_HEAD; cell.border = BORDER; cell.alignment = Alignment(horizontal="center")
    ws.column_dimensions["C"].width = 14; ws.column_dimensions["D"].width = 10; ws.column_dimensions["E"].width = 40
    r += 1
    t_create = lc.get("create", (None,))[0]
    for key in ("create", "echo", "start", "ready", "create→应用启动", "create→业务就绪", "pause", "connect", "resume_echo", "resume_ready", "connect→业务就绪", "kill"):
        if key not in lc:
            continue
        i0, i1, det = lc[key]
        vals = [LC_NAME.get(key, key), time.strftime("%H:%M:%S", time.localtime(i0)) + f".{int((i0 % 1) * 1000):03d}",
                time.strftime("%H:%M:%S", time.localtime(i1)) + f".{int((i1 % 1) * 1000):03d}", round(i1 - i0, 3), det]
        for c, v in enumerate(vals, 1):
            cell = ws.cell(r, c, v); cell.font = F_TXT_B if "→" in key else F_TXT; cell.border = BORDER
            cell.fill = FILL_KEY if "→" in key else PatternFill(); cell.number_format = "0.000" if c == 4 else "General"
        r += 1
    r += 1
    ws.cell(r, 1, "写入按分类").font = F_H; r += 1
    for c, h in enumerate(["阶段", "分类", "快照结论", "文件数", "字节(MB)"], 1):
        cell = ws.cell(r, c, h); cell.font = F_HEAD; cell.fill = FILL_HEAD; cell.border = BORDER; cell.alignment = Alignment(horizontal="center")
    ws.column_dimensions["E"].width = 40
    r += 1
    for ph, ct in (("A", catA), ("B", catB)):
        for (cls, op), (n, b) in sorted(ct.items(), key=lambda kv: (kv[0][0], -kv[1][1])):
            for c, v in enumerate([ph, cls, op, n, round(b / 1048576.0, 2)], 1):
                cell = ws.cell(r, c, v); cell.font = F_TXT; cell.border = BORDER
            r += 1
    r += 1
    ws.cell(r, 1, "结论与建议").font = F_H; r += 1
    for i, t in enumerate(conclusions, 1):
        c = ws.cell(r, 1, f"{i}."); c.font = F_TXT_B; c.alignment = WRAP; c.border = BORDER
        c = ws.cell(r, 2, t); c.font = F_TXT; c.alignment = WRAP; c.border = BORDER
        ws.row_dimensions[r].height = 15 * (len(t) // 90 + 1)
        r += 1

    # 2 写入清单（全部）
    rows = []
    for r_ in sorted(writes.values(), key=lambda x: (x["ph"], x["t_first"] if x["t_first"] else 9e9, x["path"])):
        b = base.get(r_["ph"]) or 0
        rows.append([r_["ph"], r_["cls"], r_["path"], r_["op"], r_["size"] if r_["size"] != "" else "",
                     r_["size0"] if r_["size0"] != "" else "", fmt_counter(r_["ev"], W_EV),
                     (f"+{r_['t_first'] - b:.2f}" if r_["t_first"] else ""), (f"+{r_['t_last'] - b:.2f}" if r_["t_last"] else ""),
                     "目录" if r_["isdir"] else ""])
    sheet("写入清单(全部)", ["阶段", "分类", "路径", "快照结论", "结束后大小(B)", "修改前大小(B)", "inotify 事件", "首次事件(+s)", "末次事件(+s)", "类型"],
          rows, [6, 26, 110, 18, 14, 14, 44, 12, 12, 6], fill_key_cols=(3,))
    # 3 读取清单（非系统库）
    rows = []
    for r_ in sorted(reads.values(), key=lambda x: (x["ph"], x["t_first"], x["path"])):
        b = base.get(r_["ph"]) or 0
        rows.append([r_["ph"], r_["cls"], r_["path"], fmt_counter(r_["ev"], R_EV), f"+{r_['t_first'] - b:.2f}", f"+{r_['t_last'] - b:.2f}"])
    sheet("读取清单(非系统库)", ["阶段", "分类", "路径", "事件", "首次(+s)", "末次(+s)"], rows, [6, 26, 120, 20, 12, 12], fill_key_cols=(3,))
    # 4 系统库读取按目录
    rows = [[ph, d_, n] for (ph, d_), n in sorted(lib_reads.items(), key=lambda kv: (kv[0][0], -kv[1]))]
    sheet("系统库读取按目录", ["阶段", "目录", "打开次数"], rows, [6, 120, 10])
    # 5 插件市场目录
    rows = [[k, v[0], round(v[1] / 1048576.0, 2)] for k, v in sorted(plugin_dirs.items(), key=lambda kv: -kv[1][1])]
    sheet("插件市场目录", ["插件目录(.tmp/plugins/plugins/…)", "文件数", "MB"], rows, [50, 10, 10])
    # 6 原始汇总输出
    ws = wb.create_sheet("原始汇总输出")
    ws.sheet_view.showGridLines = False; ws.column_dimensions["A"].width = 160
    for i, ln in enumerate(open(os.path.join(d, "summary.txt"), encoding="utf-8").read().splitlines(), 1):
        ws.cell(i, 1, ln).font = Font(name="Consolas", size=9)
    xlsx = os.path.join(out_dir, "沙箱拉起到应用就绪-读写操作报告_%s.xlsx" % time.strftime("%Y%m%d_%H%M%S"))
    wb.save(xlsx)
    print("XLSX ->", xlsx)

    # ── Word / Markdown ──
    def dur(key):
        return f"{lc[key][1] - lc[key][0]:.3f}s" if key in lc else "—"
    doc = []
    doc.append(("h1", a.title))
    doc.append(("p", f"被测：anzhu 新模板 4cf9a1c4 / 快照 777e36b5，create 不挂载；模板不带启动命令，由脚本 start_cmd 在沙箱内后台拉起 uvicorn。采集时间 {ts}，沙箱 {meta.get('sandbox_id', '')}。完整文件清单见同目录 Excel。"))
    doc.append(("h2", "1. 时间线（lifecycle-ops 单台计时，22:06）"))
    tl = [["阶段", "耗时", "说明"]]
    notes = {"create": "create 调用", "echo": "沙箱内 echo ok 跑通", "start": "下发拉起命令 0.028s，轮询 /healthz 第 19 次才 200（uvicorn 冷启动）",
             "ready": "init HTTP 200 → /readyz 200（Codex 已启动）", "create→应用启动": "含 create + echo", "create→业务就绪": "端到端：create 下发到应用就绪",
             "pause": "", "connect": "恢复", "resume_echo": "", "resume_ready": "/readyz 首探即 200（内存快照里 uvicorn/codex 都在）", "connect→业务就绪": "", "kill": ""}
    for key in ("create", "echo", "start", "ready", "create→应用启动", "create→业务就绪", "pause", "connect", "resume_echo", "resume_ready", "connect→业务就绪", "kill"):
        if key in lc:
            tl.append([LC_NAME.get(key, key), dur(key), notes.get(key, "")])
    doc.append(("table", tl))
    doc.append(("p", f"本次采集因带 inotify 监听与快照，启动段 {durA:.1f}s、init 段 {durB:.1f}s（含观察 5s），略慢于上面的计时。"))
    doc.append(("h2", "2. 阶段 A：uvicorn 启动 → /healthz 200"))
    doc.append(("p", conclusions[0]))
    t = [["分类", "快照结论", "文件数", "MB"]] + [[cls, op, n, round(b / 1048576.0, 2)] for (cls, op), (n, b) in sorted(catA.items(), key=lambda kv: (kv[0][0], -kv[1][1]))]
    doc.append(("table", t))
    appw = [["路径", "结论", "大小(B)", "事件", "首次(+s)"]]
    for r_ in sorted(writes.values(), key=lambda x: x["t_first"] or 0):
        if r_["ph"] == "A" and r_["cls"] not in ("字节码缓存(.pyc)", "探测:启动脚本/uvicorn stdout"):
            appw.append([r_["path"].replace("/data0/www/htdocs/code", "<APP>"), r_["op"], r_["size"], fmt_counter(r_["ev"], W_EV), f"+{r_['t_first'] - A0:.2f}" if r_["t_first"] else ""])
    doc.append(("p", "应用自身的写入（不含 .pyc）："))
    doc.append(("table", appw))
    doc.append(("p", f"读取的非库文件（{len(rdA)} 个，按时间）："))
    t = [["路径", "分类", "事件", "首次(+s)"]] + [[r_["path"], r_["cls"], fmt_counter(r_["ev"], R_EV), f"+{r_['t_first'] - A0:.2f}"] for r_ in sorted(rdA, key=lambda x: x["t_first"])]
    doc.append(("table", t))
    top = collections.Counter()
    for (ph, d_), n in lib_reads.items():
        if ph == "A":
            top[d_] += n
    doc.append(("p", "系统/库文件读取按目录（前 10）：" + "；".join("%s(%d)" % (k, v) for k, v in top.most_common(10))))
    doc.append(("h2", "3. 阶段 B：POST init → /readyz 200"))
    doc.append(("p", conclusions[1]))
    doc.append(("p", conclusions[2]))
    t = [["分类", "快照结论", "文件数", "MB"]] + [[cls, op, n, round(b / 1048576.0, 2)] for (cls, op), (n, b) in sorted(catB.items(), key=lambda kv: (kv[0][0], -kv[1][1]))]
    doc.append(("table", t))
    doc.append(("p", "非插件市场的写入明细："))
    t = [["路径", "结论", "大小(B)", "事件", "首次(+s)"]]
    for r_ in sorted(writes.values(), key=lambda x: x["t_first"] or 0):
        if r_["ph"] == "B" and r_["cls"] != "codex 插件市场(git clone)" and not (r_["cls"] == "字节码缓存(.pyc)"):
            t.append([r_["path"].replace("/data/person-agent/runtime-state/codex", "<CODEX_HOME>").replace("/data0/www/htdocs/code", "<APP>"),
                      r_["op"], r_["size"], fmt_counter(r_["ev"], W_EV), f"+{r_['t_first'] - B0:.2f}" if r_["t_first"] else ""])
    doc.append(("table", t))
    doc.append(("p", f"插件市场（git clone）各目录："))
    t = [["插件目录", "文件数", "MB"]] + [[k, v[0], round(v[1] / 1048576.0, 2)] for k, v in sorted(plugin_dirs.items(), key=lambda kv: -kv[1][1])]
    doc.append(("table", t))
    doc.append(("p", f"读取的非库文件（{len(rdB)} 个）："))
    t = [["路径", "分类", "事件", "首次(+s)"]] + [[r_["path"], r_["cls"], fmt_counter(r_["ev"], R_EV), f"+{r_['t_first'] - B0:.2f}"] for r_ in sorted(rdB, key=lambda x: x["t_first"])]
    doc.append(("table", t))
    top = collections.Counter()
    for (ph, d_), n in lib_reads.items():
        if ph == "B":
            top[d_] += n
    doc.append(("p", "系统/库文件读取按目录（前 10）：" + "；".join("%s(%d)" % (k, v) for k, v in top.most_common(10))))
    doc.append(("h2", "4. 外部依赖与网络（net_check.py 实测）"))
    doc.append(("p", conclusions[5]))
    doc.append(("table", [["沙箱内访问", "结果（init 前，直连无代理）"],
                          ["https://github.com", "200（0.8s）/ 200（8.0s）/ 超时 8s 0 字节 —— 三次不同，解析到 20.247.166.64 / 20.205.243.166 / 57.155.223.240"],
                          ["https://api.github.com", "200（0.3s）", ],
                          ["https://raw.githubusercontent.com", "301 / 超时 8s"],
                          ["https://gitee.com", "200（0.5s）"],
                          ["https://mirrors.aliyun.com", "301（0.1s）"],
                          ["https://ark.cn-beijing.volces.com（模型 API）", "401（可达，无鉴权正常）"],
                          ["http://agent-otel.ke.com:4318（LANGFUSE/OTEL）", "SYN_SENT，不通"],
                          ["http://test-i.agent.platform.homeowner.ttb.test.ke.com（平台 /pa/config）", "不通 → 应用写死 timeout=10 的等待"],
                          ["DNS", "nameserver 169.254.169.253（云内 DNS）"],
                          ["代理", "无（uvicorn/codex/root 环境均无 http(s)_proxy；codex 只有 NO_PROXY=127.0.0.1,localhost）"]]))
    doc.append(("h2", "5. 进程与端口（结束时）"))
    for ln in (("init(1) → envd -port 49983(99/101) → 模板不带启动命令，脚本后台拉起 uvicorn：python3.12 -u -m uvicorn app.main:app --host 0.0.0.0 --port 8080（cwd /data0/www/htdocs/code）"
                "→ init 后 uvicorn 拉起 codex … app-server --listen stdio://（stdio 管道 JSON-RPC）+ 127.0.0.1 随机端口 OTLP 接收器（request_timing.py）→ codex fork git 同步插件。",
                "监听：0.0.0.0:8080（uvicorn）、[::]:49983（envd）、127.0.0.1:随机端口（OTLP 接收器）；对外：169.254.1.1 → 192.168.0.3:2049（挂 Turbo 时的 NFS）。",
                "结束时打开的文件：uvicorn = data/logs/app_info.log、app_error.log、/data/person-agent/control/state.sqlite(+wal/shm)、owner.lock、/tmp/.lifecycle_start.log；"
                "codex = <CODEX_HOME>/{state_5,logs_2,memories_1,goals_1,queue_1}.sqlite(+wal/shm)、tmp/arg0-linux/*/.lock。")):
        doc.append(("p", ln))
    doc.append(("h2", "6. 结论与建议"))
    for i, t_ in enumerate(conclusions[3:5], 1):
        doc.append(("p", f"{i}. {t_}"))
    doc.append(("h2", "附：方法"))
    doc.append(("p", ov[5][1]))

    md = ["# " + a.title, ""]
    for kind, v in doc:
        if kind == "h1":
            continue
        if kind == "h2":
            md += ["", "## " + v, ""]
        elif kind == "p":
            md += [v, ""]
        elif kind == "table":
            md.append("| " + " | ".join(str(x) for x in v[0]) + " |")
            md.append("|" + "---|" * len(v[0]))
            for row in v[1:]:
                md.append("| " + " | ".join(str(x) for x in row) + " |")
            md.append("")
    md_path = os.path.join(out_dir, "沙箱拉起到应用就绪-读写操作报告_%s.md" % time.strftime("%Y%m%d_%H%M%S"))
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md))
    print("MD   ->", md_path)
    try:
        import docx
        from docx import shared
        from docx.enum.table import WD_TABLE_ALIGNMENT
        from docx.oxml.ns import qn
        dd = docx.Document()
        st = dd.styles["Normal"]; st.font.name = "Microsoft YaHei"; st.font.size = shared.Pt(10)
        st.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), "Microsoft YaHei")
        for kind, v in doc:
            if kind == "h1":
                dd.add_heading(v, 0)
            elif kind == "h2":
                dd.add_heading(v, 1)
            elif kind == "p":
                dd.add_paragraph(v)
            elif kind == "table":
                tb = dd.add_table(rows=len(v), cols=len(v[0])); tb.style = "Light Grid Accent 1"; tb.alignment = WD_TABLE_ALIGNMENT.CENTER
                for i, row in enumerate(v):
                    for j, x in enumerate(row):
                        cell = tb.cell(i, j); cell.text = str(x)
                        for pr in cell.paragraphs:
                            for run in pr.runs:
                                run.font.size = shared.Pt(7.5 if len(v) > 30 else 9); run.font.name = "Microsoft YaHei"
                                run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), "Microsoft YaHei")
                                if i == 0:
                                    run.font.bold = True
                dd.add_paragraph()
        sec = dd.sections[0]
        sec.left_margin = sec.right_margin = shared.Cm(1.8); sec.top_margin = sec.bottom_margin = shared.Cm(1.8)
        docx_path = os.path.join(out_dir, "沙箱拉起到应用就绪-读写操作报告_%s.docx" % time.strftime("%Y%m%d_%H%M%S"))
        dd.save(docx_path)
        print("DOCX ->", docx_path)
    except ImportError:
        print("DOCX 跳过：没有 python-docx（pip install python-docx 后重跑 io_report.py）")
    except Exception as e:  # noqa: BLE001
        print("DOCX 失败:", type(e).__name__, str(e)[:300])


if __name__ == "__main__":
    main()
