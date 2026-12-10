#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""aio 同配置多轮（QPS 10/50/100 × 4000）对照：把各轮 phase CSV 的指标分位、成功率、各应用 create→就绪、python-server 就绪并排，
出一份 Excel + 控制台 Markdown 表。
用法：cd /root/agentsphere/lifecycle-ops && /opt/e2b-env/bin/python /root/agentsphere/aio_rounds_compare.py \\
         --run 10=lifecycle_ops_XXX_phase.csv --run 50=lifecycle_ops_YYY_phase.csv --run 100=lifecycle_ops_ZZZ_phase.csv \\
         --out aio_q10_50_100_对照.xlsx"""
import argparse
import csv
import os
import sys
from collections import OrderedDict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else ".")
import phase_excel as pe  # noqa: E402

APPS = ["python-server", "nginx", "nodejs-repl-server-22", "mcp-server-browser", "code-server", "jupyter",
        "chrome-cdp", "tigervnc", "websocat", "dbus", "fcitx5", "openbox", "autocutsel-clipboard", "autocutsel-primary"]
SHOW = ["create", "echo", "mount", "ready", "create_mount", "create_pyserver", "create_ready", "pause", "connect",
        "resume_echo", "resume_mount", "resume_ready", "connect_mount", "connect_ready", "kill"]


def load(csv_path):
    rows = pe.load_rows(csv_path)
    by = pe.pivot(rows)
    recs = [r for rn in sorted(by) for r in by[rn].values()]
    meta = pe.load_meta(os.path.splitext(csv_path)[0] + ".meta.json")
    qps = recs[0]["qps"] if recs else 0
    s = pe.summarize(recs, sla=float((meta.get("params") or {}).get("sla") or 3.0), assessed=qps == 100)
    apps = OrderedDict()
    for x in recs:
        for op, t in x["ops"].items():
            if op.startswith("app_") and t["status"] == "ok" and t["issue"]:
                apps.setdefault(op[4:], []).append(t["ret"] - t["issue"])
    py = {k: [t["ret"] - t["issue"] for x in recs for op, t in x["ops"].items() if op == k and t["status"] == "ok"]
          for k in ("pyserver_health", "pyserver_ready")}
    py["create→pyserver"] = [float(x["ops"]["pyserver_health"]["ret"]) - float(x["ops"]["create"]["issue"])
                              for x in recs if x["ops"].get("pyserver_health", {}).get("status") == "ok"
                              and x["ops"].get("create", {}).get("status") == "ok"]
    err = os.path.splitext(csv_path)[0] + ".errors.csv"
    n_err = sum(1 for _ in pe.load_rows(err)) if os.path.exists(err) else 0
    wall = (meta.get("rounds") or [{}])[0].get("wall_s")
    return {"qps": qps, "recs": recs, "sum": s, "apps": apps, "py": py, "n_err": n_err, "wall": wall, "meta": meta}


def cell4(vals):
    if not vals:
        return None
    st_ = pe.stat(vals)
    return [st_["n"], st_["p50"], st_["p90"], st_["p99"], st_["max"]]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="append", required=True, help="qps=csv 路径（可重复）")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    runs = []
    for spec in a.run:
        q, p = spec.split("=", 1)
        runs.append(load(p))
    runs.sort(key=lambda r: r["qps"])

    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    F_HEAD = Font(bold=True, color="FFFFFF"); FILL_HEAD = PatternFill("solid", fgColor="305496")
    FILL_KEY = PatternFill("solid", fgColor="DDEBF7"); FILL_OK = PatternFill("solid", fgColor="C6EFCE")
    FILL_BAD = PatternFill("solid", fgColor="FCE4D6"); FILL_ALT = PatternFill("solid", fgColor="F2F2F2")
    F = Font(name="Microsoft YaHei", size=10); FB = Font(name="Microsoft YaHei", size=10, bold=True)
    C = Alignment(horizontal="center", vertical="center", wrap_text=True); L = Alignment(horizontal="left", vertical="center", wrap_text=True)
    NUM = "0.000"

    def put(ws, r, c, v, font=F, fill=None, align=None, fmt=None):
        x = ws.cell(row=r, column=c, value=v); x.font = font; x.alignment = align or L
        if fill: x.fill = fill
        if fmt: x.number_format = fmt
        return x

    wb = openpyxl.Workbook()
    # ── 1 三轮对照 ──
    ws = wb.active; ws.title = "三轮对照"; ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 44; ws.column_dimensions["B"].width = 34
    put(ws, 1, 1, "aio 生命周期压测三轮对照（同一镜像 / 配置，每轮 4000 台；业务就绪 = 七项全过）", Font(name="Microsoft YaHei", size=14, bold=True))
    put(ws, 2, 1, "指标（单位 s；n = 成功台数；★ 考核项 p90<3s 只判 QPS 100 轮）")
    c0 = 3
    for j, R in enumerate(runs):
        c = c0 + j * 5
        put(ws, 4, c, f"QPS {R['qps']}" + ("（考核轮）" if R["qps"] == 100 else ""), F_HEAD, FILL_KEY if R["qps"] == 100 else FILL_HEAD, C)
        ws.merge_cells(start_row=4, start_column=c, end_row=4, end_column=c + 4)
        for k, h in enumerate(["n", "P50", "P90", "P99", "P100"]):
            put(ws, 5, c + k, h, FB, FILL_KEY if h != "n" else FILL_HEAD, C)
    put(ws, 4, 1, "指标", F_HEAD, FILL_HEAD, C); put(ws, 5, 1, "", F_HEAD, FILL_HEAD, C); put(ws, 4, 2, "口径", F_HEAD, FILL_HEAD, C); put(ws, 5, 2, "", F_HEAD, FILL_HEAD, C)
    ws.merge_cells(start_row=4, start_column=1, end_row=5, end_column=1); ws.merge_cells(start_row=4, start_column=2, end_row=5, end_column=2)
    r = 6
    for key in SHOW:
        name, _, _, note, is_a = pe.METRIC_BY_KEY[key]
        put(ws, r, 1, ("★ " if is_a else "") + name.strip("　├└ "), FB if is_a else F)
        put(ws, r, 2, note)
        for j, R in enumerate(runs):
            c = c0 + j * 5
            m = R["sum"]["metrics"].get(key)
            if m:
                put(ws, r, c, m["n"], F, None, C, "0")
                for k, hk in enumerate(["p50", "p90", "p99", "max"]):
                    fl = None
                    if hk == "p90" and is_a and R["qps"] == 100:
                        j_ = R["sum"]["judge"][key]; fl = FILL_OK if j_["pass"] else FILL_BAD
                    put(ws, r, c + 1 + k, round(m[hk], 3), F, fl, C, NUM)
            else:
                for k in range(5):
                    put(ws, r, c + k, "—", F, None, C)
        r += 1
    ws.freeze_panes = "C6"
    # ── 2 成功率与台数 ──
    ws2 = wb.create_sheet("成功率与台数"); ws2.sheet_view.showGridLines = False
    ws2.column_dimensions["A"].width = 30; ws2.column_dimensions["B"].width = 44
    put(ws2, 1, 1, "台数 / 成功率 / 报错", FB)
    for j, R in enumerate(runs):
        put(ws2, 2, 3 + j, f"QPS {R['qps']}", F_HEAD, FILL_HEAD, C)
    put(ws2, 2, 1, "项目", F_HEAD, FILL_HEAD, C); put(ws2, 2, 2, "说明", F_HEAD, FILL_HEAD, C)
    ws2.column_dimensions["C"].width = 16; ws2.column_dimensions["D"].width = 16; ws2.column_dimensions["E"].width = 16
    rows2 = [("计划台数", "本轮 --total", lambda R: R["sum"]["counts"]["planned"], "0"),
             ("create 成功", "", lambda R: R["sum"]["counts"]["create_ok"], "0"),
             ("pause 成功", "分母 = create 成功台数", lambda R: R["sum"]["counts"]["pause_ok"], "0"),
             ("connect 成功", "分母 = pause 成功台数", lambda R: R["sum"]["counts"]["connect_ok"], "0"),
             ("kill 成功", "含 not_found；不含轮末补杀", lambda R: R["sum"]["counts"]["kill_ok"], "0"),
             ("create 成功率 %", "", lambda R: R["sum"]["rates"]["create_rate"], "0.00"),
             ("pause 成功率 %", "", lambda R: R["sum"]["rates"]["pause_rate"], "0.00"),
             ("connect 成功率 %", "", lambda R: R["sum"]["rates"]["connect_rate"], "0.00"),
             ("kill 成功率 %", "", lambda R: R["sum"]["rates"]["kill_rate"], "0.00"),
             ("业务就绪成功台数", "就绪探针首次 200", lambda R: R["sum"]["counts"]["ready_ok"], "0"),
             ("报错行数（errors.csv）", "全部非 ok/非 skipped 阶段行", lambda R: R["n_err"], "0"),
             ("轮墙钟（s）", "create → kill 相结束", lambda R: R["wall"], "0.0")]
    r = 3
    for name, note, g, fmt in rows2:
        put(ws2, r, 1, name); put(ws2, r, 2, note)
        for j, R in enumerate(runs):
            v = g(R); put(ws2, r, 3 + j, round(v, 2) if isinstance(v, float) else v, F, None, C, fmt)
        r += 1
    r += 1
    put(ws2, r, 1, "失败明细（按阶段 × 状态）", FB); r += 1
    for j, R in enumerate(runs):
        put(ws2, r, 1, f"QPS {R['qps']}", FB); put(ws2, r, 2, pe._cnt(R["sum"]["fail"]) or "无"); r += 1
    # ── 3 各应用就绪 ──
    ws3 = wb.create_sheet("各应用就绪"); ws3.sheet_view.showGridLines = False
    ws3.column_dimensions["A"].width = 26; ws3.column_dimensions["B"].width = 40
    put(ws3, 1, 1, "create 下发 → 各业务进程首次就绪（沙箱内 watcher 0.1s 粒度；热快照里应用恢复时已在跑，数值主要是探测延迟，为上界）", FB)
    for j, R in enumerate(runs):
        c = 3 + j * 5
        put(ws3, 3, c, f"QPS {R['qps']}", F_HEAD, FILL_HEAD, C); ws3.merge_cells(start_row=3, start_column=c, end_row=3, end_column=c + 4)
        for k, h in enumerate(["n", "P50", "P90", "P99", "P100"]):
            put(ws3, 4, c + k, h, FB, FILL_KEY, C)
        for cc in range(c, c + 5):
            ws3.column_dimensions[openpyxl.utils.get_column_letter(cc)].width = 9
    put(ws3, 3, 1, "应用", F_HEAD, FILL_HEAD, C); put(ws3, 4, 1, "", F_HEAD, FILL_HEAD, C)
    put(ws3, 3, 2, "判定方式", F_HEAD, FILL_HEAD, C); put(ws3, 4, 2, "", F_HEAD, FILL_HEAD, C)
    ws3.merge_cells(start_row=3, start_column=1, end_row=4, end_column=1); ws3.merge_cells(start_row=3, start_column=2, end_row=4, end_column=2)
    r = 5
    items = [(a_, "HTTP 应答" if a_ in APPS[:7] else "supervisord RUNNING") for a_ in APPS]
    items += [("pyserver_health 段（echo ok 后→/health 200）", "客户端轮询 0.2s"), ("create→py-server就绪", "create 下发 → /health 首次 200"),
              ("python-server 进程启动→就绪", "沙箱时钟；热快照里为原始实例时间线")]
    for name, how in items:
        put(ws3, r, 1, name); put(ws3, r, 2, how)
        for j, R in enumerate(runs):
            c = 3 + j * 5
            vals = R["apps"].get(name) if name in APPS else R["py"].get({"pyserver_health 段（echo ok 后→/health 200）": "pyserver_health", "create→py-server就绪": "create→pyserver", "python-server 进程启动→就绪": "pyserver_ready"}.get(name, ""), [])
            v = cell4(vals)
            if v:
                put(ws3, r, c, v[0], F, None, C, "0")
                for k in range(4):
                    put(ws3, r, c + 1 + k, round(v[1 + k], 3), F, None, C, NUM)
            else:
                for k in range(5):
                    put(ws3, r, c + k, "—", F, None, C)
        r += 1
    ws3.freeze_panes = "C5"
    # ── 4 口径 ──
    ws4 = wb.create_sheet("口径说明"); ws4.sheet_view.showGridLines = False; ws4.column_dimensions["A"].width = 140
    notes = [
        "配置：aio 热快照 1524d282:4347afe1（env-aio.sh），每台 create 挂自己的 SFS Turbo 子路径 /beike_anzhu/test{idx} → /home/gerr，sfsTurboId 直接传脚本。",
        "业务就绪 = 最后一个应用就绪：python-server 8091/health 200 ∧ nginx 8080 / nodejs-repl 8092 / mcp-server-browser 8100 / code-server 8200 / jupyter 8888 应答 ∧ Chrome CDP /json/version 200（aio-ready.txt）。",
        "create→py-server就绪 = create 下发 → 8091 /health 首次 200（客户端 0.2s 轮询）；pyserver_start/pyserver_ready = 进程启动时刻（沙箱时钟）及其到首次 200 的耗时，热快照里进程在 create 前 ~26.5s 已起，该耗时反映原始实例。",
        "app_<name> = create 下发 → 该业务进程首次就绪：echo ok 后沙箱内 watcher（0.1s 一轮，逐个 curl；supervisord 状态类后台查）；热快照里应用恢复时已在跑，数值主要是探测延迟（watcher 启动 + 每应用 ~0.15s），为上界。",
        "pause/kill 一次 100 台、间隔 5s（40 批），pause 不重试，kill 被拒退避重试 6 次；报错全部记入 *.errors.csv（status_code / request_id / 平台 body / headers）。",
        "pause 的 429 = APIGW.0308 网关按用户限流 1200 次/分钟（100 台/5s 贴线），第 13 批 / 第 37 批被拒；该台 connect 记 skipped(pause未成功)，kill 正常。",
    ]
    for i, t in enumerate(notes, 1):
        put(ws4, i, 1, t, F, None, L)
    wb.save(a.out)
    print("XLSX ->", a.out)

    # ── 控制台 Markdown ──
    print("\n| 指标 | " + " | ".join(f"QPS {R['qps']}" + ("★" if R["qps"] == 100 else "") for R in runs) + " |")
    print("|---|" + "---|" * len(runs))
    for key in SHOW:
        name, _, _, _, is_a = pe.METRIC_BY_KEY[key]
        cells = []
        for R in runs:
            m = R["sum"]["metrics"].get(key)
            cells.append(f"{m['p50']:.3f} / {m['p90']:.3f} / {m['p99']:.3f} / {m['max']:.3f}（n={m['n']}）" if m else "—")
        print(f"| {'★ ' if is_a else ''}{name.strip('　├└ ')} | " + " | ".join(cells) + " |")
    print("\n| 台数/成功率 | " + " | ".join(f"QPS {R['qps']}" for R in runs) + " |")
    print("|---|" + "---|" * len(runs))
    for name, note, g, fmt in rows2:
        print(f"| {name} | " + " | ".join(str(round(g(R), 2) if isinstance(g(R), float) else g(R)) for R in runs) + " |")
    print("\n| 应用 create→就绪 (P50/P90) | " + " | ".join(f"QPS {R['qps']}" for R in runs) + " |")
    print("|---|" + "---|" * len(runs))
    for name, how in items:
        cells = []
        for R in runs:
            vals = R["apps"].get(name) if name in APPS else R["py"].get({"pyserver_health 段（echo ok 后→/health 200）": "pyserver_health", "create→py-server就绪": "create→pyserver", "python-server 进程启动→就绪": "pyserver_ready"}.get(name, ""), [])
            v = cell4(vals); cells.append(f"{v[1]:.3f} / {v[2]:.3f}（n={v[0]}）" if v else "—")
        print(f"| {name} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main()
