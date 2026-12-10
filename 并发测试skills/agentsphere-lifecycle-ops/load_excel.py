# -*- coding: utf-8 -*-
"""load 定速加载（lifecycle_ops_bench.py --mode load）结果 → Excel。
五个 sheet：定速汇总（每秒一档 + 全量合计的 p50/p90/p99）/ 分快照 / 逐台明细 / 下发节奏 / 口径说明。

独立运行:  python load_excel.py --csv <lifecycle_ops_*_load.csv> [--meta <同名.meta.json>] --out <报告.xlsx>
被 bench 调用:  --mode load 跑完自动生成（run_load 末尾 import load_excel; build(...)）。

口径（与 make_excel.py / report_p5090.py 一致）：
  - 样本 = status==ok 且 elapsed>=0；失败/超时不进分位数，单独计数
  - 分位数 = 排序后按 (n-1)×p/100 线性插值，与 bench 控制台同法
  - 端到端两行为派生：e2e_create = create + create_verify，e2e_resume = pause + resume + resume_verify，
    逐台把各段相加后再取分位（不是分位数相加），各段均 ok 才计入
  - 每台归属的档 = 它被下发（create 发出）时所处的时段（默认每 1s 一档）
  - --skip-pause 轮次（meta.params.skip_pause）：只测 create→echo ok 一条线，pause→connect→echo ok 各行标「未测」，
    「全链路成功」= create→echo ok 成功
"""
import argparse
import csv
import io
import json
import os
import statistics as st
import sys
import time
from collections import Counter, OrderedDict

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

E2E = OrderedDict([
    ("e2e_create", ("create", "create_verify")),
    ("e2e_resume", ("pause", "resume", "resume_verify")),
])
METRICS = [
    ("e2e_create", "create→echo ok（端到端）",
     "create 发出 → 首条 echo ok 跑通 = create + create_verify 逐台相加"),
    ("create", "　├ create", "create 调用耗时（发出 → 返回）"),
    ("create_verify", "　└ create_verify",
     "create 返回 → 首条 echo ok 跑通（含失败重试与 0.1s 重试间隔）"),
    ("e2e_resume", "pause→connect→echo ok（端到端）",
     "pause 发出 → connect → 首条 echo ok 跑通 = pause + resume + resume_verify 逐台相加"),
    ("pause", "　├ pause", "pause 调用耗时"),
    ("resume", "　├ connect", "connect(paused) 恢复调用耗时"),
    ("resume_verify", "　└ resume_verify",
     "connect 返回 → 首条 echo ok 跑通（含失败重试与等待）"),
    ("kill", "kill", "kill 主动销毁"),
]
COUNT_ROWS = [
    ("planned", "计划台数", "num"),
    ("flows", "实际下发台数", "num"),
    ("create_ok", "create 成功", "num"),
    ("e2e_create_ok", "create→echo ok 成功", "num"),
    ("e2e_resume_ok", "pause→connect→echo ok 成功", "num"),
    ("chain_ok", "全链路成功（两端到端都成功）", "num"),
    ("kill_ok", "kill 成功", "num"),
    ("create_rate", "create 成功率（%）", "dec1"),
    ("chain_rate", "全链路成功率（%）", "dec1"),
    ("achieved_qps", "实际下发 QPS（下发台数 ÷ 档时长）", "dec1"),
]
COUNT_NOTES = {
    "planned": "档时长 × 总 QPS（合计 = 总台数）",
    "flows": "实际发出 create 的台数",
    "achieved_qps": "开环节拍器实际达成",
    "chain_rate": "create→echo ok 与 pause→connect→echo ok 都成功",
}
# 逐台明细里各指标列的表头（METRICS 的 name 带树形装饰，这里用短名）
HEAD3 = {"e2e_create": "create→echo ok", "create": "create", "create_verify": "create_verify",
         "e2e_resume": "pause→connect→echo ok", "pause": "pause", "resume": "connect",
         "resume_verify": "resume_verify", "kill": "kill"}
PAUSE_KEYS = ("e2e_resume", "pause", "resume", "resume_verify")


def create_only(meta):
    """--skip-pause 轮次：只测 create→echo ok 一条线（create→echo ok→kill），pause→connect→echo ok 未测。"""
    return bool((meta.get("params") or {}).get("skip_pause"))


def metrics_for(meta):
    co = create_only(meta)
    return [m for m in METRICS if not (co and m[0] in PAUSE_KEYS)]


def count_rows_for(meta):
    if not create_only(meta):
        return COUNT_ROWS
    return [(k, "全链路成功（create→echo ok；本轮未测 pause 线）" if k == "chain_ok" else n, t)
            for k, n, t in COUNT_ROWS if k != "e2e_resume_ok"]


def count_note(key, meta):
    if key == "chain_rate" and create_only(meta):
        return "create→echo ok 成功即计入（本轮未测 pause 线）"
    return COUNT_NOTES.get(key, "")


def percentile(vals, p):
    vals = sorted(vals)
    k = (len(vals) - 1) * p / 100.0
    f = int(k)
    c = min(f + 1, len(vals) - 1)
    return vals[f] if f == c else vals[f] + (vals[c] - vals[f]) * (k - f)


def load_rows(path):
    with io.open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def load_meta(meta_path):
    if meta_path and os.path.exists(meta_path):
        with io.open(meta_path, encoding="utf-8") as f:
            return json.load(f)
    return {}


def group_flows(rows):
    """CSV 长表 → 每台一条记录。ops[op] = (elapsed, status, detail, off)。"""
    flows = OrderedDict()
    for r in rows:
        key = (int(r["wid"]), int(r["seq"]))
        f = flows.get(key)
        if f is None:
            f = flows[key] = {
                "wid": int(r["wid"]), "seq": int(r["seq"]), "sid": "", "level": int(r["level"]),
                "qps": int(r["qps"]), "ref": r.get("ref", ""), "snap": r.get("snap", ""),
                "sched_ts": float(r.get("sched_ts") or 0),
                "issue_ts": float(r.get("issue_ts") or 0),
                "late_ms": float(r.get("late_ms") or 0), "ops": OrderedDict()}
        if r.get("sid") and r["sid"] != "-" and not f["sid"]:
            f["sid"] = r["sid"]
        f["ops"][r["op"]] = (float(r["elapsed"]), r["status"], r.get("detail", ""),
                             float(r.get("off") or 0))
    return list(flows.values())


def val(f, key):
    """该台该指标的成功值；派生项要求各段都 ok。失败/缺失 → None。"""
    if key in E2E:
        vs = []
        for o in E2E[key]:
            t = f["ops"].get(o)
            if not t or t[1] != "ok":
                return None
            vs.append(t[0])
        return sum(vs)
    t = f["ops"].get(key)
    return t[0] if t and t[1] == "ok" else None


def stat(vals):
    vals = sorted(vals)
    if not vals:
        return None
    return {"n": len(vals), "min": vals[0], "p50": percentile(vals, 50),
            "p90": percentile(vals, 90), "p99": percentile(vals, 99),
            "max": vals[-1], "mean": st.mean(vals)}


def summarize(flows, planned=None, dur=None, co=False):
    """一组台数的统计：各指标分位 + 台数/成功率 + 失败计数 + 发令延迟。co=只测 create 线的轮次。"""
    out = {"flows": len(flows), "metrics": {}, "counts": {}, "fail": Counter()}
    c = out["counts"]
    n = len(flows)
    c["planned"] = planned if planned is not None else n
    c["flows"] = n
    c["create_ok"] = sum(1 for f in flows if val(f, "create") is not None)
    c["e2e_create_ok"] = sum(1 for f in flows if val(f, "e2e_create") is not None)
    c["e2e_resume_ok"] = sum(1 for f in flows if val(f, "e2e_resume") is not None)
    c["chain_ok"] = sum(1 for f in flows
                        if val(f, "e2e_create") is not None
                        and (co or val(f, "e2e_resume") is not None))
    c["kill_ok"] = sum(1 for f in flows
                       if f["ops"].get("kill") and f["ops"]["kill"][1] == "ok")
    c["create_rate"] = c["create_ok"] / n * 100 if n else 0.0
    c["chain_rate"] = c["chain_ok"] / n * 100 if n else 0.0
    c["achieved_qps"] = n / dur if dur else 0.0
    for key, _, _ in METRICS:
        out["metrics"][key] = stat([v for v in (val(f, key) for f in flows)
                                    if v is not None])
    for f in flows:                       # 失败按「台 × 操作」各计 1 次（不随指标重复）
        for o, t in f["ops"].items():
            if t[1] != "ok":
                out["fail"][f"{o}:{t[1]}"] += 1
    out["late"] = stat([f["late_ms"] for f in flows])
    return out


def level_label(lv, cum, dur):
    unit = "秒" if dur and abs(float(dur) - 1.0) < 1e-9 else "档"
    return f"第{lv}{unit}·累计{cum}台"


def level_table(flows, meta):
    """→ (levels, {level: [flows]})。levels = [{lv, qps, cum, dur, planned, label}]，顺序以 meta 为准。"""
    by = {}
    for f in flows:
        by.setdefault(f["level"], []).append(f)
    levels = []
    for L in (meta.get("levels") or []):
        lv, qps, dur = int(L["level"]), int(L["qps"]), float(L["dur"])
        cum = int(L.get("cum") or sum(L["n"]))
        levels.append({"lv": lv, "qps": qps, "cum": cum, "dur": dur,
                       "planned": int(sum(L["n"])), "label": level_label(lv, cum, dur)})
    if not levels:
        for lv in sorted(by):
            levels.append({"lv": lv, "qps": by[lv][0]["qps"], "cum": None, "dur": None,
                           "planned": None, "label": f"档{lv}"})
    return levels, by


def _p(s, k, nd=3):
    return round(s[k], nd) if s else "—"


def hms(ts):
    return time.strftime("%H:%M:%S", time.localtime(ts)) + f".{int((ts % 1) * 1000):03d}"


# ── 控制台摘要（bench 的 TXT 报告也用） ──────────────────────────
def summary_lines(csv_path, meta_path=None):
    flows = group_flows(load_rows(csv_path))
    meta = load_meta(meta_path)
    co = create_only(meta)
    levels, by = level_table(flows, meta)
    out = ["\n定速加载汇总（单位 s；n=成功样本；每台归属其下发时所处的档"
           + ("；本轮只测 create→echo ok，--skip-pause" if co else "") + "）"]
    if co:
        out.append(f"{'档':<18}{'下发':>6}{'create成功':>10}{'create→echo p50':>17}{'p90':>8}{'p99':>8}"
                   f"{'pause线':>10}{'全链路':>7}{'发令延迟p99':>13}")
    else:
        out.append(f"{'档':<18}{'下发':>6}{'create成功':>10}{'create→echo p50':>17}{'p90':>8}{'p99':>8}"
                   f"{'pause→connect→echo p50':>25}{'p90':>8}{'p99':>8}{'全链路':>7}{'发令延迟p99':>13}")
    rows = [(L["label"], summarize(by.get(L["lv"], []), L["planned"], L["dur"], co)) for L in levels]
    rows.append(("合计", summarize(flows, meta.get("total"), meta.get("duration"), co)))
    for label, s in rows:
        a, b, L = s["metrics"]["e2e_create"], s["metrics"]["e2e_resume"], s["late"]
        tail = (f"{s['counts']['chain_ok']:>7}"
                f"{(str(round(L['p99'], 1)) + 'ms') if L else '-':>13}")
        if co:
            out.append(f"{label:<18}{s['flows']:>6}{s['counts']['create_ok']:>10}"
                       f"{str(_p(a, 'p50')):>17}{str(_p(a, 'p90')):>8}{str(_p(a, 'p99')):>8}"
                       f"{'未测':>10}" + tail)
        else:
            out.append(f"{label:<18}{s['flows']:>6}{s['counts']['create_ok']:>10}"
                       f"{str(_p(a, 'p50')):>17}{str(_p(a, 'p90')):>8}{str(_p(a, 'p99')):>8}"
                       f"{str(_p(b, 'p50')):>25}{str(_p(b, 'p90')):>8}{str(_p(b, 'p99')):>8}" + tail)
    fails = "、".join(f"{k}×{v}" for k, v in rows[-1][1]["fail"].most_common()) or "0（全部成功）"
    out.append(f"失败/其他（全量合计）：{fails}")
    return out


# ── 样式（沿用 make_excel.py 配色） ─────────────────────────────
F_HEAD = F_TXT = F_TXT_B = F_TITLE = None
FILL_HEAD = FILL_KEY = FILL_GRP = FILL_ALT = FILL_E2E = FILL_BAD = FILL_TOT = None
BORDER = CENTER = LEFT = None
NUMFMT = "0.000"


def _init_styles():
    global F_HEAD, F_TXT, F_TXT_B, F_TITLE, FILL_HEAD, FILL_KEY, FILL_GRP, FILL_ALT
    global FILL_E2E, FILL_BAD, FILL_TOT, BORDER, CENTER, LEFT
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    F_HEAD = Font(name="微软雅黑", size=10, bold=True, color="FFFFFF")
    F_TXT = Font(name="微软雅黑", size=10)
    F_TXT_B = Font(name="微软雅黑", size=10, bold=True)
    F_TITLE = Font(name="微软雅黑", size=14, bold=True)
    FILL_HEAD = PatternFill("solid", fgColor="0D7D8C")
    FILL_KEY = PatternFill("solid", fgColor="1F6FEB")
    FILL_GRP = PatternFill("solid", fgColor="E3F1F3")
    FILL_ALT = PatternFill("solid", fgColor="F4F7F9")
    FILL_E2E = PatternFill("solid", fgColor="FFF4D6")
    FILL_BAD = PatternFill("solid", fgColor="FDEEEE")
    FILL_TOT = PatternFill("solid", fgColor="E8F0FE")
    THIN = Side(style="thin", color="C9D4DB")
    BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
    CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
    LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)


def cell(ws, r, c, v, font=None, fill=None, align=None, fmt_=None, border=True):
    x = ws.cell(row=r, column=c, value=v)
    x.font = font or F_TXT
    x.alignment = align or LEFT
    if fill:
        x.fill = fill
    if fmt_:
        x.number_format = fmt_
    if border:
        x.border = BORDER
    return x


def set_widths(ws, widths):
    from openpyxl.utils import get_column_letter
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w


def band(ws, r, text, fill, last_col):
    cell(ws, r, 1, text, F_TXT_B, fill)
    for c in range(2, last_col + 1):
        cell(ws, r, c, None, F_TXT_B, fill)
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=last_col)


def wide(ws, r, text, last_col, font=None, fill=None, height=None):
    cell(ws, r, 1, text, font or F_TXT, fill, LEFT, border=False)
    for c in range(2, last_col + 1):
        cell(ws, r, c, None, font or F_TXT, fill, LEFT, border=False)
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=last_col)
    if height:
        ws.row_dimensions[r].height = height


def _snap_id(s):
    return s.split(":", 1)[1] if ":" in s else s


# ── Excel ─────────────────────────────────────────────────────
def build(csv_path, meta_path=None, out=None):
    from openpyxl import Workbook
    _init_styles()
    flows = group_flows(load_rows(csv_path))
    meta = load_meta(meta_path)
    levels, by = level_table(flows, meta)
    if not levels:
        raise SystemExit("CSV 里没有可用的分档数据")
    snaps = meta.get("refs") or list(dict.fromkeys(f["ref"] for f in flows))
    n_snaps = max(len(snaps), 1)
    t0 = meta.get("t0_epoch") or (min(f["issue_ts"] for f in flows) if flows else 0)
    p = meta.get("params", {})
    qps = int(p.get("qps") or levels[0]["qps"])
    total = int(meta.get("total") or len(flows))
    duration = float(meta.get("duration") or 0.0)
    workers = meta.get("workers", [])
    lag_p99 = max((w.get("lag_ms", {}).get("p99", 0) for w in workers), default=0)
    lag_max = max((w.get("lag_ms", {}).get("max", 0) for w in workers), default=0)
    labels = {L["lv"]: L["label"] for L in levels}
    co = create_only(meta)
    mets = metrics_for(meta)
    # 各档 + 全量合计；合计列 = 全部台数（planned=总台数，dur=加载时长 → 实际 QPS）
    cols = [(L["label"], summarize(by.get(L["lv"], []), L["planned"], L["dur"], co)) for L in levels]
    cols.append(("合计", summarize(flows, total, duration, co)))
    ncol = 2 + 4 * len(cols)

    wb = Workbook()
    ws = wb.active
    ws.title = "定速汇总"
    ws.sheet_view.showGridLines = False
    set_widths(ws, [34, 58] + [9] * (4 * len(cols)))

    # ── 标题与测试信息 ──
    r = 1
    wide(ws, r, f"AgentSphere 沙箱生命周期定速加载｜{n_snaps} 快照 × {qps // n_snaps} QPS"
                f"（总 {qps} QPS）· 共 {total} 台" + ("｜只测 create→echo ok" if co else ""), ncol, F_TITLE)
    r += 1
    b_txt = f"每 {p.get('bucket_seconds', '?')}s 一档"
    flow_txt = ("create→echo ok→kill（--skip-pause：只测 create→echo ok 一条线，pause→connect→echo ok 未测）"
                if co else "create→echo ok→pause→connect→echo ok→kill")
    info = [
        ("测试时间", f"{meta.get('run_at', '')}（服务器本地时间）；T0 = {hms(t0) if t0 else ''}"),
        ("执行命令", meta.get("cmd", "")),
        ("加载方式", "开环固定速率：每个快照 1 个子进程 + 独立节拍器，按固定 QPS 等间隔下发 create，"
                     f"累计到总台数即停；每台独立跑 {flow_txt}"
                     + (f"；pause 失败重试 {p.get('pause_retry')} 次" if p.get("pause_retry") else "")
                     + (f"；kill 被拒重试 {p.get('kill_retry')} 次（指数退避）"
                        if p.get("kill_retry") else "")),
        ("分档表", "；".join(f"{lab}（{s['counts']['planned']} 台）" for lab, s in cols[:-1])
                 + f"；{b_txt}"),
        ("快照", "｜".join(f"w{i}={_snap_id(s)[:8]}" for i, s in enumerate(snaps))),
        ("发令器", f"事件循环延迟 p99 最大 {lag_p99}ms / max {lag_max}ms"
                  + ("（⚠ 发令器可能饱和，读数含客户端排队）" if lag_p99 > 50 else "（未饱和）")),
    ]
    for k, v in info:
        cell(ws, r, 1, k, F_TXT_B, None, LEFT, border=False)
        cell(ws, r, 2, v, F_TXT, None, LEFT, border=False)
        for c in range(3, ncol + 1):
            cell(ws, r, c, None, F_TXT, None, LEFT, border=False)
        ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=ncol)
        r += 1
    r += 1

    def level_header(r0, first_cols):
        for c, h in enumerate(first_cols, 1):
            cell(ws, r0, c, h, F_HEAD, FILL_HEAD, CENTER)
            cell(ws, r0 + 1, c, None, F_HEAD, FILL_HEAD, CENTER)
            ws.merge_cells(start_row=r0, start_column=c, end_row=r0 + 1, end_column=c)
        for i, (lab, _) in enumerate(cols):
            c0 = len(first_cols) + 1 + i * 4
            fill_h = FILL_KEY if lab == "合计" else FILL_HEAD
            cell(ws, r0, c0, lab.replace("·", "\n"), F_HEAD, fill_h, CENTER)
            for c in range(c0 + 1, c0 + 4):
                cell(ws, r0, c, None, F_HEAD, fill_h, CENTER)
            ws.merge_cells(start_row=r0, start_column=c0, end_row=r0, end_column=c0 + 3)
            for j, h in enumerate(["n", "p50", "p90", "p99"]):
                cell(ws, r0 + 1, c0 + j, h, F_TXT_B, FILL_KEY if h != "n" else FILL_GRP, CENTER)
        ws.row_dimensions[r0 + 1].height = 20
        return r0 + 2

    # ── 一、时延汇总 ──
    band(ws, r, f"一、时延汇总｜全部 {n_snaps} 个快照合计（单位：秒；n = 成功样本数）", FILL_GRP, ncol)
    r += 1
    r = level_header(r, ["指标", "口径"])
    for i, (key, name, note) in enumerate(mets):
        cell(ws, r, 1, name, F_TXT_B if key in E2E or key in ("create_verify", "resume_verify") else F_TXT)
        cell(ws, r, 2, note, F_TXT)
        for j, (lab, s) in enumerate(cols):
            fill = FILL_E2E if key in E2E else (FILL_TOT if lab == "合计" else (FILL_ALT if i % 2 else None))
            font = F_TXT_B if key in E2E or key in ("create_verify", "resume_verify") else F_TXT
            m = s["metrics"][key]
            c0 = 3 + j * 4
            if m:
                cell(ws, r, c0, m["n"], font, fill, CENTER, "0")
                for k, hk in enumerate(["p50", "p90", "p99"]):
                    cell(ws, r, c0 + 1 + k, round(m[hk], 3), font, fill, CENTER, NUMFMT)
            else:
                for k in range(4):
                    cell(ws, r, c0 + k, "—", F_TXT, fill, CENTER)
        r += 1
    r += 1

    # ── 二、台数与成功率（每档 1 列 + 合计） ──
    band(ws, r, "二、台数与成功率（按档）", FILL_GRP, ncol)
    r += 1
    cell(ws, r, 1, "指标", F_HEAD, FILL_HEAD, CENTER)
    cell(ws, r, 2, "说明", F_HEAD, FILL_HEAD, CENTER)
    for j, (lab, _) in enumerate(cols):
        cell(ws, r, 3 + j, lab.replace("·", "\n"), F_HEAD,
             FILL_KEY if lab == "合计" else FILL_HEAD, CENTER)
    for c in range(3 + len(cols), ncol + 1):
        cell(ws, r, c, None, F_HEAD, FILL_HEAD)
    ws.row_dimensions[r].height = 30
    r += 1
    for i, (key, name, kind) in enumerate(count_rows_for(meta)):
        bold = kind == "dec1" and key.endswith("rate")
        cell(ws, r, 1, name, F_TXT_B if bold else F_TXT)
        cell(ws, r, 2, count_note(key, meta), F_TXT)
        for j, (lab, s) in enumerate(cols):
            v = s["counts"][key]
            fill = FILL_TOT if lab == "合计" else (FILL_ALT if i % 2 else None)
            if kind == "num":
                cell(ws, r, 3 + j, int(v), F_TXT, fill, CENTER, "0")
            else:
                cell(ws, r, 3 + j, round(v, 1), F_TXT_B if bold else F_TXT, fill, CENTER, "0.0")
        r += 1
    for name, k in [("发令延迟 p50（ms）", "p50"), ("发令延迟 p99（ms）", "p99"),
                    ("发令延迟 max（ms）", "max")]:
        cell(ws, r, 1, name, F_TXT)
        cell(ws, r, 2, "节拍器目标时刻 → 实际下发时刻", F_TXT)
        for j, (lab, s) in enumerate(cols):
            L = s["late"]
            cell(ws, r, 3 + j, round(L[k], 1) if L else "—", F_TXT,
                 FILL_TOT if lab == "合计" else None, CENTER, "0.0")
        r += 1
    fails_all = cols[-1][1]["fail"]
    r += 1
    fail_txt = "、".join(f"{k}×{v}" for k, v in fails_all.most_common()) or "无（全部成功）"
    wide(ws, r, f"失败/其他（全量合计）：{fail_txt}", ncol, F_TXT_B,
         FILL_BAD if fails_all else None)
    r += 2
    band(ws, r, "分档说明", FILL_GRP, ncol)
    r += 1
    for t in [
        f"总 {qps} QPS 固定不变，均摊到 {n_snaps} 个快照（每快照 {qps // n_snaps} QPS），"
        f"各快照由独立子进程等间隔下发，累计 {total} 台即停，加载时长 {duration:g}s；{b_txt}。",
        "每台归属的档 = 它被下发（create 发出）时所处的时段：第 1 档 ≈ 第 1~100 台，第 2 档 ≈ 第 101~200 台……"
        + (f"单台链路（{flow_txt.split('（')[0]}）约 1~2s，所以在途台数 ≈ QPS × 单台耗时，"
           if co else "单台全链路约 2~6s，所以在途台数 ≈ QPS × 单台耗时，")
        + "越靠后的档在途越多（这是定速加载的自然口径）。",
        "「合计」列 = 全部台数不分档的总体分位数。「发令延迟」= 节拍器目标时刻到实际下发时刻的差，"
        "反映压测机自身是否跟得上节拍；p99 超过 50ms 说明发令器饱和，时延读数含客户端排队。",
    ]:
        wide(ws, r, t, ncol, height=30)
        r += 1
    ws.freeze_panes = "C9"

    # ── 分快照 ──
    ws2 = wb.create_sheet("分快照")
    ws2.sheet_view.showGridLines = False
    heads2 = ["快照#", "快照ID", "档", "QPS", "下发", "全链路成功"]
    for key, _, _ in mets:
        heads2 += [f"{key} p50", f"{key} p90", f"{key} p99"]
    set_widths(ws2, [7, 40, 18, 7, 7, 10] + [10] * (3 * len(mets)))
    for c, h in enumerate(heads2, 1):
        cell(ws2, 1, c, h, F_HEAD, FILL_KEY if h[-4:] in (" p50", " p90", " p99") else FILL_HEAD,
             CENTER)
    ws2.freeze_panes = "G2"
    r2 = 2
    for si, s in enumerate(snaps):
        mine = [f for f in flows if f["ref"] == s]
        fill = FILL_ALT if si % 2 else None
        rows2 = [(L["label"], L["qps"], summarize([f for f in by.get(L["lv"], []) if f["ref"] == s],
                                                 None, L["dur"], co)) for L in levels]
        rows2.append(("合计", qps // n_snaps, summarize(mine, co=co)))
        for lab, qq, sm in rows2:
            is_tot = lab == "合计"
            vals = [si + 1, _snap_id(s), lab, qq, sm["flows"], sm["counts"]["chain_ok"]]
            for c, v in enumerate(vals, 1):
                cell(ws2, r2, c, v, F_TXT_B if is_tot else F_TXT, FILL_TOT if is_tot else fill,
                     LEFT if c == 2 else CENTER, "0" if isinstance(v, int) else None)
            c = 7
            for key, _, _ in mets:
                s_ = sm["metrics"][key]
                for k in ("p50", "p90", "p99"):
                    cell(ws2, r2, c, round(s_[k], 3) if s_ else "—",
                         F_TXT_B if key in E2E or is_tot else F_TXT,
                         FILL_E2E if key in E2E else (FILL_TOT if is_tot else fill),
                         CENTER, NUMFMT if s_ else None)
                    c += 1
            r2 += 1
    r2 += 1
    for t in [
        "每行 = 一个快照在一个档内的全部台数（该档时长 × 每快照 QPS）；「合计」行 = 该快照的全部台数。",
        "派生行口径同「定速汇总」：e2e_create = create + create_verify，"
        + ("逐台相加后取分位（本轮未测 pause 线）。" if co else
           "e2e_resume = pause + resume + resume_verify，逐台相加后取分位。"),
    ]:
        wide(ws2, r2, t, len(heads2), height=30)
        r2 += 1

    # ── 逐台明细 ──
    ws3 = wb.create_sheet("逐台明细")
    ws3.sheet_view.showGridLines = False
    heads3 = ["进程", "序号", "档", "QPS", "快照#", "快照ID", "sandbox_id",
              "计划下发 t+", "实际下发 t+", "发令延迟ms"] + [HEAD3[k] for k, _, _ in mets] + \
             ["全程(→kill完成)", "结果", "备注"]
    c_full, c_res, c_note = 11 + len(mets), 12 + len(mets), 13 + len(mets)
    set_widths(ws3, [6, 6, 18, 7, 7, 40, 40, 12, 12, 11] + [11] * len(mets) + [22, 18, 60])
    for c, h in enumerate(heads3, 1):
        cell(ws3, 1, c, h, F_HEAD,
             FILL_KEY if h in ("create→echo ok", "pause→connect→echo ok") else FILL_HEAD, CENTER)
    ws3.freeze_panes = "H2"
    r3 = 2
    order = sorted(flows, key=lambda f: (f["issue_ts"], f["wid"], f["seq"]))
    for i, f in enumerate(order):
        fill = FILL_ALT if i % 2 else None
        try:
            si = snaps.index(f["ref"]) + 1
        except ValueError:
            si = ""
        cell(ws3, r3, 1, f["wid"], F_TXT, fill, CENTER, "0")
        cell(ws3, r3, 2, f["seq"], F_TXT, fill, CENTER, "0")
        cell(ws3, r3, 3, labels.get(f["level"], f"档{f['level']}"), F_TXT, fill, CENTER)
        cell(ws3, r3, 4, f["qps"], F_TXT, fill, CENTER, "0")
        cell(ws3, r3, 5, si, F_TXT, fill, CENTER, "0")
        cell(ws3, r3, 6, _snap_id(f["ref"]), F_TXT, fill)
        cell(ws3, r3, 7, f["sid"], F_TXT, fill)
        cell(ws3, r3, 8, round(f["sched_ts"] - t0, 3), F_TXT, fill, CENTER, NUMFMT)
        cell(ws3, r3, 9, round(f["issue_ts"] - t0, 3), F_TXT, fill, CENTER, NUMFMT)
        cell(ws3, r3, 10, round(f["late_ms"], 1), F_TXT, fill, CENTER, "0.0")
        c = 11
        for key, _, _ in mets:
            v = val(f, key)
            if v is not None:
                cell(ws3, r3, c, round(v, 3), F_TXT_B if key in E2E else F_TXT,
                     FILL_E2E if key in E2E else fill, CENTER, NUMFMT)
            elif key in E2E:
                cell(ws3, r3, c, "—", F_TXT, fill, CENTER)
            else:
                t = f["ops"].get(key)
                if t is None:
                    cell(ws3, r3, c, "", F_TXT, fill, CENTER)
                elif t[1] == "ok":
                    cell(ws3, r3, c, round(t[0], 3), F_TXT, fill, CENTER, NUMFMT)
                else:
                    cell(ws3, r3, c, t[1], F_TXT, FILL_BAD, CENTER)
            c += 1
        last_off = max((t[3] for t in f["ops"].values()), default=0.0)
        cell(ws3, r3, c_full, round(last_off, 3) if f["ops"] else "", F_TXT, fill, CENTER, NUMFMT)
        bads = [f"{o}:{t[1]}" for o, t in f["ops"].items() if t[1] != "ok"]
        result = ("全部成功" if (val(f, "e2e_create") is not None
                                and (co or val(f, "e2e_resume") is not None) and not bads)
                  else "；".join(bads) or "未完成")
        cell(ws3, r3, c_res, result, F_TXT, None if result == "全部成功" else FILL_BAD)
        notes = []
        for o in ("create_verify", "resume_verify"):
            t = f["ops"].get(o)
            if t and t[1] == "ok" and t[2] and t[2] != "attempt1":
                notes.append(f"{o} {t[2]}")
            elif t and t[1] != "ok":
                notes.append(f"{o} {t[2][:60]}")
        for o in ("create", "pause", "resume", "kill"):
            t = f["ops"].get(o)
            if t and t[1] != "ok":
                notes.append(f"{o} {t[2][:60]}")
            elif t and o == "kill" and t[2].startswith("attempt"):
                notes.append(f"kill {t[2]}（被拒后退避重试，等待计入 kill 耗时）")
            elif t and o == "kill" and t[2] == "not_found":
                notes.append("kill 时沙箱已不存在")
        cell(ws3, r3, c_note, "；".join(notes), F_TXT, fill)
        r3 += 1
    n_detail = r3 - 2

    # ── 下发节奏 ──
    ws4 = wb.create_sheet("下发节奏")
    ws4.sheet_view.showGridLines = False
    heads4 = ["t+（秒）", "计划 QPS", "实际下发", "完成销毁", "在途台数"]
    set_widths(ws4, [12, 12, 12, 12, 12])
    for c, h in enumerate(heads4, 1):
        cell(ws4, 1, c, h, F_HEAD, FILL_HEAD, CENTER)
    horizon = 0
    for f in flows:
        fin = f["issue_ts"] + max((t[3] for t in f["ops"].values()), default=0.0)
        horizon = max(horizon, int(fin - t0) + 1)
    horizon = max(horizon, int(duration) + 1)
    planned_qps = [round(qps * max(0.0, min(duration, s + 1) - max(0.0, s)), 1)
                   for s in range(horizon + 1)]
    issued = [0] * (horizon + 1)
    finished = [0] * (horizon + 1)
    for f in flows:
        s = int(f["issue_ts"] - t0)
        if 0 <= s <= horizon:
            issued[s] += 1
        fin = int(f["issue_ts"] + max((t[3] for t in f["ops"].values()), default=0.0) - t0)
        if 0 <= fin <= horizon:
            finished[fin] += 1
    r4 = 2
    inflight = 0
    for s in range(horizon + 1):
        inflight += issued[s] - finished[s]
        fill = FILL_ALT if s % 2 else None
        for c, v in enumerate([s, planned_qps[s], issued[s], finished[s], inflight], 1):
            cell(ws4, r4, c, v, F_TXT, fill, CENTER, "0.0" if c == 2 else "0")
        r4 += 1
    wide(ws4, r4 + 1, "按墙钟秒统计：实际下发 = 该秒内发出 create 的台数；完成销毁 = 该秒内 kill 返回的台数；"
                      "在途 = 累计下发 − 累计完成。计划 QPS 为固定速率在该秒内的加权值。", 5, height=30)

    # ── 口径说明 ──
    ws5 = wb.create_sheet("口径说明")
    ws5.sheet_view.showGridLines = False
    set_widths(ws5, [120])
    kill_retry = int(p.get("kill_retry") or 0)
    notes5 = [
        "1. 样本筛选：仅 status=ok 的样本参与分位数；失败/超时单独计数（见「二、台数与成功率」的失败合计与逐台明细）。"
        "分位数 = 排序后按 (n-1)×p/100 线性插值，与 bench 控制台同法。",
        "2. create→echo ok（端到端）= create + create_verify 逐台相加；create_verify 锚点 = create 返回，"
        "探针 exec `echo ok`（user=root, cwd=/root），首条命令成功那一刻 = 可用时刻，含失败重试与 0.1s 重试间隔。",
        ("3. 本轮 --skip-pause：只测 create→echo ok 一条线（每台 create→echo ok→kill），pause→connect→echo ok 未测，"
         "表中标「未测」；「全链路成功」= create→echo ok 成功。"
         if co else
         "3. pause→connect→echo ok（端到端）= pause + resume(connect) + resume_verify 逐台相加；"
         "resume_verify 锚点 = connect 返回。三段连续发出，中间无等待。pause 默认单次调用、被拒（如 429 "
         "too many inflight pausing）不重试而是计失败；--pause-retry N 时重试等待计入 pause 耗时（detail 记 attempt 次数）。"),
        "4. 端到端行为派生：逐台把各段相加后再取分位（不是分位数相加），各段均成功才计入。",
        "5. 定速加载（开环）：不论上一台是否完成，节拍器按固定 QPS 等间隔下发 create，直到累计总台数；"
        "「每秒增长 100 台」指到达速率 100 QPS，不是在途并发数（在途 ≈ QPS × 单台耗时）。",
        "6. 分档：每台归属的档 = 它被下发（create 发出）时所处的时段（默认每 1s 一档），"
        "第 k 档 ≈ 累计第 (k−1)×QPS+1 ~ k×QPS 台；「合计」= 全部台数不分档。",
        "7. kill：每台流程末尾主动销毁"
        + (f"；被拒（平台账号级 429 限流）时按指数退避重试至多 {kill_retry} 次（0.5s 起翻倍、上限 8s），"
           "重试等待计入该台 kill 耗时（detail 记 attempt 次数），不影响 create→echo 读数" if kill_retry else "")
        + "；流程异常中断的台由子进程收尾清扫再 kill，仍失败的台由父进程再试，并受沙箱 TTL 兜底。",
        "8. restart：当前 SDK/平台无 restart 接口，定速模式不测。",
    ]
    for i, t in enumerate(notes5):
        wide(ws5, 1 + i, t, 1, height=34)

    if out is None:
        out = os.path.splitext(csv_path)[0] + ".xlsx"
    if os.path.isdir(out):
        out = os.path.join(out, os.path.splitext(os.path.basename(csv_path))[0] + ".xlsx")
    wb.save(out)
    return out, n_detail


def main():
    ap = argparse.ArgumentParser(description="load CSV -> Excel（按秒分档 + 合计 的 p50/p90/p99）")
    ap.add_argument("--csv", required=True)
    ap.add_argument("--meta", default=None, help="同名 .meta.json（分档表/命令/发令器状态）")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    for ln in summary_lines(a.csv, a.meta):
        print(ln)
    out, n = build(a.csv, a.meta, a.out)
    print(f"OK detail rows = {n}")
    print(f"OK written: {out}")


if __name__ == "__main__":
    main()
