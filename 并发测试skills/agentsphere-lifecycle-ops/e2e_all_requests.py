#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
全部请求端到端时延汇总：多轮 load 合并 CSV → 一份 Excel + 控制台 Markdown 表。

每轮 × 每档，输出全部请求的两条端到端时延（派生口径同 load_excel.py）：
  create→echo ok         = create + create_verify
  pause→connect→echo ok  = pause + resume + resume_verify
Sheet：轮次合计 / 整体时间线 / 分档汇总 / 逐请求明细 / 各档全部请求时延 / 口径说明

用法：
  python e2e_all_requests.py --run lifecycle_ops_<ts>_load.csv [--run ...] --out <xlsx>
  同名 .meta.json 自动带上（分档表、--skip-pause 标记、T0）；--run 的先后 = 表内轮次顺序。
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import load_excel as LE  # noqa: E402

LINES = (("e2e_create", "create→echo ok"), ("e2e_resume", "pause→connect→echo ok"))
LINE_OPS = {"e2e_create": ("create", "create_verify"),
            "e2e_resume": ("pause", "resume", "resume_verify")}
STAT_KEYS = ("n", "min", "p50", "p90", "p99", "max", "mean")
STAT_HEAD = ("n", "min", "p50", "p90", "p99", "max", "均值")
C_NAME, P_NAME = "create→echo ok", "pause→connect→echo ok"

NOTES = [
    f"{C_NAME} 端到端 = create（发出 create 请求 → 返回 sandbox）+ create_verify（create 返回 → 首条 echo ok 返回 ok）；"
    "首条 echo 成功那一刻记完，之后的 kill 不计入。",
    f"{P_NAME} 端到端 = pause + resume(connect) + resume_verify（connect 返回 → 首条 echo ok 返回 ok）；"
    "pause / connect / echo 任一失败，该台该线没有时延，计入「pause 线失败台数」。",
    "n = 该线全部成功请求数；min / p50 / p90 / p99 / max / 均值都基于这全部请求；分位数为升序后线性插值，"
    "与各轮 Excel「定速汇总」一致。",
    "档 = 该台 create 发出时所处的秒（第 k 秒 · 累计 k×100 台）；下发台数 = 该档实际下发台数。",
    "「只测 create→echo ok」轮次（--skip-pause）没有 pause 线数据，pause 线各格为 — / 未测。",
    "逐请求明细按 轮次 → 档 → 计划下发时刻 排序；备注 = 失败原因（429 等）；各档全部请求时延 = 每行一条线，升序。",
    "整体时间线：首个 create 下发时刻 = 全部请求 issue_ts 的最小值；末个 echo ok 返回时刻 = max(issue_ts + create + create_verify)；"
    "整体端到端 = 两者之差 = 下发跨度 + 末台自身 create→echo ok；k% 完成 = 自首个 create 下发起、已有 k% 的请求 echo ok 返回的时刻；"
    "时刻为服务器本地时间，t+ 相对该轮 T0（meta.t0_epoch）。",
]


def collect(csv_path):
    meta_path = (csv_path[:-4] if csv_path.endswith(".csv") else csv_path) + ".meta.json"
    flows = LE.group_flows(LE.load_rows(csv_path))
    meta = LE.load_meta(meta_path)
    levels, by = LE.level_table(flows, meta)
    return {"csv": csv_path, "meta": meta, "flows": flows, "levels": levels, "by": by,
            "co": LE.create_only(meta), "t0": meta.get("t0_epoch")}


def label_of(run):
    return f"{len(run['flows'])} 台" + ("（只测 create→echo ok）" if run["co"] else "（全链路）")


def flow_of(run):
    return "只测 create→echo ok（--skip-pause）" if run["co"] else "全链路 create→echo ok→pause→connect→echo ok→kill"


def line_stat(flows, key):
    return LE.stat([v for v in (LE.val(f, key) for f in flows) if v is not None])


def line_fail(flows, key, co):
    """该线已发出请求但没有端到端时延的台数（--skip-pause 轮次的 pause 线不计）。"""
    if key == "e2e_resume" and co:
        return 0
    first = LINE_OPS[key][0]
    return sum(1 for f in flows if LE.val(f, key) is None and f["ops"].get(first) is not None)


def line_result(f, key, co):
    """该台该线的结果文字 + 备注（失败原因）。"""
    if LE.val(f, key) is not None:
        return "成功", ""
    if key == "e2e_resume":
        if co:
            return "未测（--skip-pause）", ""
        if LE.val(f, "e2e_create") is None:
            return "未执行（create 线未成功）", ""
    for o in LINE_OPS[key]:
        t = f["ops"].get(o)
        if t is None:
            return f"未执行（缺 {o}）", ""
        if t[1] != "ok":
            return f"{o} {t[1]}", t[2][:80]
    return "—", ""


# ── Excel 片段 ────────────────────────────────────────────────

def put_stat(ws, r, c, st, font=None, fill=None):
    """写 7 格 n/min/p50/p90/p99/max/均值；st 为 None 全部写 —。"""
    for i, k in enumerate(STAT_KEYS):
        if st is None:
            v, fmt_ = "—", None
        elif k == "n":
            v, fmt_ = st[k], None
        else:
            v, fmt_ = round(st[k], 3), LE.NUMFMT
        LE.cell(ws, r, c + i, v, font, fill, LE.CENTER, fmt_)


def put_head(ws, r, lead, last_col):
    """两行表头：lead = [(列号, 标题)] 竖向合并；随后两条线各 7 列组头 + 子头；末列 pause 线失败台数。"""
    for c, t in lead:
        LE.cell(ws, r, c, t, LE.F_HEAD, LE.FILL_HEAD, LE.CENTER)
        ws.merge_cells(start_row=r, start_column=c, end_row=r + 1, end_column=c)
    for c, name in ((4, C_NAME), (11, P_NAME)):
        LE.cell(ws, r, c, f"{name} 端到端（全部请求）", LE.F_HEAD, LE.FILL_KEY, LE.CENTER)
        for i in range(1, 7):
            LE.cell(ws, r, c + i, None, LE.F_HEAD, LE.FILL_KEY, LE.CENTER)
        ws.merge_cells(start_row=r, start_column=c, end_row=r, end_column=c + 6)
        for i, h in enumerate(STAT_HEAD):
            LE.cell(ws, r + 1, c + i, h, LE.F_HEAD, LE.FILL_HEAD, LE.CENTER)
    LE.cell(ws, r, last_col, "pause 线失败台数", LE.F_HEAD, LE.FILL_HEAD, LE.CENTER)
    ws.merge_cells(start_row=r, start_column=last_col, end_row=r + 1, end_column=last_col)


def put_row(ws, r, c0, flows, co, font=None, fill=None):
    """一条线组：create 7 格 + pause 7 格 + 失败数；c0 = create 组起始列。"""
    put_stat(ws, r, c0, line_stat(flows, "e2e_create"), font, fill or LE.FILL_E2E)
    if co:
        put_stat(ws, r, c0 + 7, None, None, None)
        LE.cell(ws, r, c0 + 14, "未测", font, fill, LE.CENTER)
    else:
        put_stat(ws, r, c0 + 7, line_stat(flows, "e2e_resume"), font, fill or LE.FILL_E2E)
        LE.cell(ws, r, c0 + 14, line_fail(flows, "e2e_resume", co), font, fill, LE.CENTER)


def sheet_totals(ws, runs, stamp):
    LE.wide(ws, 1, "全部请求端到端时延 · 按轮次合计（单位 s；每行 = 该轮全部请求）", 18, LE.F_TITLE)
    LE.wide(ws, 2, f"生成 {stamp}；n = 该线全部成功请求数；分位数线性插值，口径同各轮 Excel「定速汇总」", 18)
    put_head(ws, 4, ((1, "轮次"), (2, "流程"), (3, "总台数")), 18)
    r = 6
    for run in runs:
        LE.cell(ws, r, 1, label_of(run), LE.F_TXT_B)
        LE.cell(ws, r, 2, flow_of(run))
        LE.cell(ws, r, 3, len(run["flows"]), align=LE.CENTER)
        put_row(ws, r, 4, run["flows"], run["co"], LE.F_TXT_B)
        r += 1
    LE.set_widths(ws, [24, 42, 9] + [8] * 14 + [13])
    ws.freeze_panes = "D6"


def sheet_levels(ws, runs, stamp):
    LE.wide(ws, 1, "全部请求端到端时延 · 各轮次逐档（单位 s；每行 = 该档全部请求）", 18, LE.F_TITLE)
    LE.wide(ws, 2, f"生成 {stamp}；档 = create 发出时所处的秒；— = 该档该线无成功请求", 18)
    put_head(ws, 4, ((1, "档"), (2, "累计台数"), (3, "下发台数")), 18)
    r = 6
    for run in runs:
        LE.band(ws, r, label_of(run), LE.FILL_GRP, 18)
        r += 1
        for L in run["levels"]:
            fs = run["by"].get(L["lv"], [])
            LE.cell(ws, r, 1, L["label"], align=LE.CENTER)
            LE.cell(ws, r, 2, L["cum"] if L["cum"] is not None else "—", align=LE.CENTER)
            LE.cell(ws, r, 3, len(fs), align=LE.CENTER)
            put_row(ws, r, 4, fs, run["co"])
            r += 1
        LE.cell(ws, r, 1, "合计", LE.F_TXT_B, LE.FILL_TOT, LE.CENTER)
        LE.cell(ws, r, 2, len(run["flows"]), LE.F_TXT_B, LE.FILL_TOT, LE.CENTER)
        LE.cell(ws, r, 3, len(run["flows"]), LE.F_TXT_B, LE.FILL_TOT, LE.CENTER)
        put_row(ws, r, 4, run["flows"], run["co"], LE.F_TXT_B, LE.FILL_TOT)
        r += 2
    LE.set_widths(ws, [18, 10, 10] + [8] * 14 + [13])
    ws.freeze_panes = "D6"


# ── 整体时间线：首个 create 下发 → 末个 echo ok 返回 ───────────────

def hms(x, date=False):
    ms = int(round(x * 1000))
    fmt = "%Y-%m-%d %H:%M:%S" if date else "%H:%M:%S"
    return time.strftime(fmt, time.localtime(ms // 1000)) + f".{ms % 1000:03d}"


def timeline(run):
    """只用 create→echo ok 成功的台；echo ok 返回时刻 = issue_ts + create + create_verify。"""
    ok = [f for f in run["flows"] if LE.val(f, "e2e_create") is not None]
    if not ok:
        return None

    def issued(f):
        return f["issue_ts"]

    def echoed(f):
        return f["issue_ts"] + f["ops"]["create"][0] + f["ops"]["create_verify"][0]

    f1, fl, f2 = (min(ok, key=issued), max(ok, key=issued), max(ok, key=echoed))
    t_first, t_lastc, t_last = issued(f1), issued(fl), echoed(f2)
    return {"n": len(ok), "t0": run["t0"], "first": t_first, "last_create": t_lastc, "last": t_last,
            "batch": t_last - t_first, "span": t_lastc - t_first, "last_own": t_last - issued(f2),
            "e2e": sorted(echoed(f) - issued(f) for f in ok),
            "done": sorted(echoed(f) - t_first for f in ok)}


def sheet_timeline(ws, runs):
    last = 16
    LE.wide(ws, 1, "整体时间线 · 首个 create 下发 → 末个 echo ok 返回（每轮一行；create→echo ok 全部成功请求）", last, LE.F_TITLE)
    LE.wide(ws, 2, "服务器本地时间，括号内 t+ 相对该轮 T0；整体端到端 = 末个 echo ok 返回 − 首个 create 下发 = 下发跨度 + 末台自身 create→echo ok", last)
    heads = ["轮次", "T0", "首个 create 下发", "最后 1 个 create 下发", "末个 echo ok 返回", "整体端到端(s)",
             "下发跨度(s)", "末台自身 e2e(s)", "请求级 p50", "p90", "p99", "max",
             "50% 完成(s)", "90% 完成(s)", "99% 完成(s)", "有效速率(个/s)"]
    for c, h in enumerate(heads, 1):
        LE.cell(ws, 3, c, h, LE.F_HEAD, LE.FILL_HEAD, LE.CENTER)
    r = 4
    for run in runs:
        tl = timeline(run)
        LE.cell(ws, r, 1, label_of(run), LE.F_TXT_B, align=LE.CENTER)
        if tl is None:
            for c in range(2, last + 1):
                LE.cell(ws, r, c, "—", align=LE.CENTER)
            r += 1
            continue
        t0 = tl["t0"] if tl["t0"] else tl["first"]

        def at(x):
            return f"{hms(x)}（t+{round(x - t0, 3) + 0.0:.3f}s）"   # +0.0 去掉负零

        LE.cell(ws, r, 2, hms(t0, date=True), align=LE.CENTER)
        LE.cell(ws, r, 3, at(tl["first"]), align=LE.CENTER)
        LE.cell(ws, r, 4, at(tl["last_create"]), align=LE.CENTER)
        LE.cell(ws, r, 5, at(tl["last"]), LE.F_TXT_B, LE.FILL_E2E, LE.CENTER)
        nums = [tl["batch"], tl["span"], tl["last_own"]] + [LE.percentile(tl["e2e"], p) for p in (50, 90, 99)] \
            + [tl["e2e"][-1]] + [LE.percentile(tl["done"], p) for p in (50, 90, 99)] \
            + [tl["n"] / tl["batch"]]
        for i, v in enumerate(nums):
            LE.cell(ws, r, 6 + i, round(v, 3), LE.F_TXT_B if i == 0 else None,
                    LE.FILL_E2E if i == 0 else None, LE.CENTER, LE.NUMFMT)
        r += 1
    LE.set_widths(ws, [24, 22, 26, 26, 26] + [13] * 11)
    ws.freeze_panes = "B4"


def print_timeline_md(runs):
    print("\n### 整体时间线（首个 create 下发 → 末个 echo ok 返回）")
    print("| 轮次 | 首个 create 下发 | 最后 1 个 create 下发 | 末个 echo ok 返回 | 整体端到端(s) | 下发跨度(s) | 末台自身 e2e(s) | 50% 完成(s) | 90% 完成(s) | 99% 完成(s) |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for run in runs:
        tl = timeline(run)
        if tl is None:
            continue
        t0 = tl["t0"] if tl["t0"] else tl["first"]
        row = [label_of(run), hms(tl["first"]), hms(tl["last_create"]), hms(tl["last"]),
               f"{tl['batch']:.3f}", f"{tl['span']:.3f}", f"{tl['last_own']:.3f}"]
        row += [f"{LE.percentile(tl['done'], p):.3f}" for p in (50, 90, 99)]
        print("| " + " | ".join(row) + " |")


def sheet_detail(ws, runs):
    heads = ["轮次", "档", "累计台数", "序号", "sandbox_id", "快照", "下发时刻 t+(s)",
             f"{C_NAME} 端到端(s)", "create 线结果", f"{P_NAME} 端到端(s)", "pause 线结果", "备注"]
    for c, h in enumerate(heads, 1):
        LE.cell(ws, 1, c, h, LE.F_HEAD, LE.FILL_HEAD, LE.CENTER)
    r = 2
    for run in runs:
        lab = label_of(run)
        cum_of = {L["lv"]: L["cum"] for L in run["levels"]}
        for f in sorted(run["flows"], key=lambda x: (x["level"], x["sched_ts"], x["wid"])):
            vc, vp = LE.val(f, "e2e_create"), LE.val(f, "e2e_resume")
            rc, nc = line_result(f, "e2e_create", run["co"])
            rp, np_ = line_result(f, "e2e_resume", run["co"])
            tplus = f["sched_ts"] - run["t0"] if run.get("t0") and f["sched_ts"] else None
            LE.cell(ws, r, 1, lab, align=LE.CENTER)
            LE.cell(ws, r, 2, f["level"], align=LE.CENTER)
            LE.cell(ws, r, 3, cum_of.get(f["level"], "—"), align=LE.CENTER)
            LE.cell(ws, r, 4, f["seq"], align=LE.CENTER)
            LE.cell(ws, r, 5, f["sid"] or "-", align=LE.CENTER)
            LE.cell(ws, r, 6, f["snap"][:8], align=LE.CENTER)
            LE.cell(ws, r, 7, "—" if tplus is None else round(tplus, 3) + 0.0, align=LE.CENTER,
                    fmt_=None if tplus is None else LE.NUMFMT)
            LE.cell(ws, r, 8, "—" if vc is None else round(vc, 3), align=LE.CENTER,
                    fmt_=None if vc is None else LE.NUMFMT)
            LE.cell(ws, r, 9, rc, align=LE.CENTER)
            LE.cell(ws, r, 10, "—" if vp is None else round(vp, 3), align=LE.CENTER,
                    fmt_=None if vp is None else LE.NUMFMT)
            LE.cell(ws, r, 11, rp, align=LE.CENTER)
            LE.cell(ws, r, 12, nc or np_)
            r += 1
    LE.set_widths(ws, [24, 6, 10, 8, 38, 10, 14, 20, 30, 26, 34, 70])
    ws.freeze_panes = "H2"
    ws.auto_filter.ref = f"A1:L{r - 1}"


def sheet_dist(ws, runs, stamp):
    mx = max(len(fs) for run in runs for fs in run["by"].values())
    LE.wide(ws, 1, "各档全部请求时延 · 升序排列（单位 s；每行 = 一轮一档一条线的全部请求，第 k 列 = 第 k 小的请求）", 12, LE.F_TITLE)
    LE.wide(ws, 2, f"生成 {stamp}；失败的请求没有时延，不占位（n < 下发台数即该档有失败）", 12)
    for c, h in enumerate(("轮次", "档", "线", "n"), 1):
        LE.cell(ws, 3, c, h, LE.F_HEAD, LE.FILL_HEAD, LE.CENTER)
    for i in range(1, mx + 1):
        LE.cell(ws, 3, 4 + i, i, LE.F_HEAD, LE.FILL_HEAD, LE.CENTER)
    r = 4
    for run in runs:
        for L in run["levels"]:
            fs = run["by"].get(L["lv"], [])
            for key, name in LINES:
                if key == "e2e_resume" and run["co"]:
                    continue
                vals = sorted(v for v in (LE.val(f, key) for f in fs) if v is not None)
                LE.cell(ws, r, 1, label_of(run), align=LE.CENTER)
                LE.cell(ws, r, 2, L["label"], align=LE.CENTER)
                LE.cell(ws, r, 3, name, align=LE.CENTER)
                LE.cell(ws, r, 4, len(vals), align=LE.CENTER)
                for i, v in enumerate(vals, 1):
                    LE.cell(ws, r, 4 + i, round(v, 3), align=LE.CENTER, fmt_=LE.NUMFMT)
                r += 1
    LE.set_widths(ws, [24, 18, 22, 6] + [7] * mx)
    ws.freeze_panes = "E4"


# ── 控制台 Markdown ──────────────────────────────────────────

def _m(v):
    return "—" if v is None else f"{v:.3f}"


def _cells(flows, key):
    s = line_stat(flows, key)
    if s is None:
        return ["—"] * 7
    return [str(s["n"])] + [_m(s[k]) for k in STAT_KEYS[1:]]


MD_HEAD = ("| 档 | 累计 | 下发 | n | min | p50 | p90 | p99 | max | 均值 | n | min | p50 | p90 | p99 | max | 均值 | pause线失败 |\n"
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")


def print_markdown(runs):
    print("\n### 轮次合计")
    print(MD_HEAD)
    for run in runs:
        row = [label_of(run), "只测create线" if run["co"] else "全链路", str(len(run["flows"]))]
        row += _cells(run["flows"], "e2e_create")
        row += ["—"] * 7 + ["未测"] if run["co"] else (
            _cells(run["flows"], "e2e_resume") + [str(line_fail(run["flows"], "e2e_resume", run["co"]))])
        print("| " + " | ".join(row) + " |")
    for run in runs:
        print(f"\n### {label_of(run)} · 逐档")
        print(MD_HEAD)
        for L in run["levels"]:
            fs = run["by"].get(L["lv"], [])
            row = [str(L["lv"]), str(L["cum"] or "—"), str(len(fs))] + _cells(fs, "e2e_create")
            row += ["—"] * 7 + ["未测"] if run["co"] else (
                _cells(fs, "e2e_resume") + [str(line_fail(fs, "e2e_resume", run["co"]))])
            print("| " + " | ".join(row) + " |")
        row = ["合计", str(len(run["flows"])), str(len(run["flows"]))] + _cells(run["flows"], "e2e_create")
        row += ["—"] * 7 + ["未测"] if run["co"] else (
            _cells(run["flows"], "e2e_resume") + [str(line_fail(run["flows"], "e2e_resume", run["co"]))])
        print("| " + " | ".join(row) + " |")


def main():
    ap = argparse.ArgumentParser(description="全部请求端到端时延汇总（多轮 load CSV → Excel）")
    ap.add_argument("--run", action="append", required=True, metavar="CSV",
                    help="lifecycle_ops_<ts>_load.csv，可多次；同名 .meta.json 自动带上；先后 = 表内顺序")
    ap.add_argument("--out", required=True, help="输出 xlsx")
    a = ap.parse_args()
    runs = [collect(p) for p in a.run]
    LE._init_styles()
    from openpyxl import Workbook
    wb = Workbook()
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    sheet_totals(wb.active, runs, stamp)
    wb.active.title = "轮次合计"
    sheet_timeline(wb.create_sheet("整体时间线"), runs)
    sheet_levels(wb.create_sheet("分档汇总"), runs, stamp)
    sheet_detail(wb.create_sheet("逐请求明细"), runs)
    sheet_dist(wb.create_sheet("各档全部请求时延"), runs, stamp)
    ws = wb.create_sheet("口径说明")
    LE.wide(ws, 1, "口径说明", 1, LE.F_TITLE)
    for i, t in enumerate(NOTES, 2):
        LE.wide(ws, i, f"{i - 1}. {t}", 1)
    LE.set_widths(ws, [150])
    wb.save(a.out)
    print(f"XLSX -> {os.path.abspath(a.out)}  轮次 {len(runs)}，逐请求 {sum(len(r['flows']) for r in runs)} 行")
    print_timeline_md(runs)
    print_markdown(runs)


if __name__ == "__main__":
    main()
