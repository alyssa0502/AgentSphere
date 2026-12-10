# -*- coding: utf-8 -*-
"""phase 分相串行（lifecycle_ops_bench.py --mode phase）结果 → Excel + 控制台汇总。

六个 sheet：汇总（各轮 × 各指标 n/P50/P90/P99/P100 + 台数与成功率 + 考核结论 + 节奏与发令器）/
分轮明细（每轮每指标 min/P50/P75/P90/P95/P99/P100/mean）/ 逐台明细（每台每阶段的下发/返回墙钟时刻 + 耗时 +
create→挂载完成 等累计）/ 批量节奏（pause/kill 每批计划时刻、实际下发、延迟、成功数、分位）/
下发节奏（create/connect/pause/kill 按墙钟秒的实际下发、完成、在途）/ 口径说明。

独立运行:  python phase_excel.py --csv <lifecycle_ops_*_phase.csv> [--meta <同名.meta.json>] [--out <报告.xlsx>]
被 bench 调用:  summarize(recs, sla, assessed)（轮末汇总，内存 recs）/ round_lines(rm) / summary_lines(csv, meta)
              / build(csv, meta) → (xlsx 路径, 逐台行数)。每轮重建一次（--excel-final-only 则只在收尾生成）。

口径：
  - 样本 = status==ok；失败/超时不进分位数、单独计数；skipped(原因) 行只表示「该台该阶段未执行」及原因
  - 阶段耗时 = 该阶段 ret_ts − issue_ts（issue = 调用发出前最后一个打点，ret = 成功返回后第一个打点）；
    echo 的 issue = create/connect 返回时刻（返回即下发，中间无 await）
  - 累计：create→挂载完成 = 挂载首次命中时刻 − create 下发时刻；create→应用启动 = 存活探针首次 200 − create 下发（模板不带
    启动命令、由脚本后台拉起 start_cmd 时才有）；create→业务就绪 = 就绪探针首次 200 − create 下发（含 start_cmd 拉起 + init_cmd
    应用初始化耗时）；connect 同理。逐台相减后取分位（不是分位数相加），两段都 ok 才计入
  - 分位数 = 排序后按 (n-1)×p/100 线性插值（与 bench 控制台同法）；P100 = max
  - 考核：QPS == assess_qps（默认 100）的轮次，create→挂载完成 / pause / connect→挂载完成 的 p90 对照 --sla；
    其他 QPS 轮同阈值只作参考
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

PHASE_ASSESS_QPS = 100          # 考核轮的 QPS 档（与 bench 一致；meta.params.assess_qps 可覆盖）

# (key, 名称, (锚点 op, 终点 op) | None, 口径, 是否考核项)
METRICS = [
    ("create", "create", None, "create 请求下发 → 返回 sandbox_id", False),
    ("echo", "　├ echo ok", None, "create 返回（即刻下发）→ 首条 echo ok 跑通；含失败重试与轮询间隔", False),
    ("mount", "　├ 挂载", None, "echo ok 返回 → /proc/self/mountinfo 首次命中挂载点且 rw；含轮询间隔", False),
    ("start", "　├ 应用启动", None, "脚本后台拉起 start_cmd（模板不带启动命令时）→ 存活探针首次 200；含拉起耗时与轮询间隔", False),
    ("ready", "　└ 业务就绪", None, "挂载命中 → 应用初始化（init_cmd）→ 就绪探针首次 200；含初始化与轮询间隔", False),
    ("create_mount", "create→挂载完成", ("create", "mount"), "create 请求下发 → 挂载首次命中（逐台相减后取分位）", True),
    ("create_start", "create→应用启动", ("create", "start"), "create 请求下发 → 存活探针首次 200（逐台相减后取分位）", False),
    ("create_pyserver", "create→py-server就绪", ("create", "pyserver_health"), "create 请求下发 → 8091 python-server /health 首次 200（--pyserver-probe）", False),
    ("create_ready", "create→业务就绪", ("create", "ready"), "create 请求下发 → 应用初始化完成、就绪探针首次 200", False),
    ("pause", "pause", None, "pause 请求下发 → 成功响应；--pause-retry 时含重试等待", True),
    ("connect", "connect", None, "connect 请求下发 → 返回会话（paused 沙箱自动 resume）", False),
    ("resume_echo", "　├ echo ok", None, "connect 返回（即刻下发）→ 首条 echo ok 跑通", False),
    ("resume_mount", "　├ 挂载", None, "echo ok 返回 → mountinfo 首次命中挂载点且 rw", False),
    ("resume_start", "　├ 应用启动", None, "冷启动 / --start-on-resume 时重跑 start_cmd → 存活探针首次 200；内存快照恢复默认跳过", False),
    ("resume_ready", "　└ 业务就绪", None, "挂载命中 → 就绪探针首次 200（内存快照恢复，默认不重新初始化）", False),
    ("connect_mount", "connect→挂载完成", ("connect", "resume_mount"), "connect 请求下发 → 挂载首次命中", True),
    ("connect_start", "connect→应用启动", ("connect", "resume_start"), "connect 请求下发 → 存活探针首次 200", False),
    ("connect_ready", "connect→业务就绪", ("connect", "resume_ready"), "connect 请求下发 → 就绪探针首次 200", False),
    ("kill", "kill", None, "kill 请求下发 → 成功响应；被拒重试的等待计入", False),
]
METRIC_BY_KEY = {m[0]: m for m in METRICS}
# 只在对应功能开启时才有样本的指标：所有轮都无数据时，控制台/Excel 不再打 "—" 行
OPTIONAL_KEYS = {"create_start", "create_pyserver", "resume_start", "connect_start"}
ASSESS_KEYS = [m[0] for m in METRICS if m[4]]
KEY_METRICS = ["create_mount", "create_ready", "pause", "connect_mount", "connect_ready", "kill"]   # 全程汇总表
OPS = [m[0] for m in METRICS if m[2] is None]
OP_NAME = {m[0]: m[1].strip("　├└ ") for m in METRICS if m[2] is None}   # op → 展示名（错误明细用）
# (key, 名称, 说明, num|dec2)
COUNT_ROWS = [
    ("planned", "计划台数", "本轮 --total", "num"),
    ("create_attempted", "create 下发", "", "num"),
    ("create_ok", "create 成功", "", "num"),
    ("echo_ok", "echo ok 成功", "", "num"),
    ("mount_ok", "挂载命中", "未配置挂载点的轮次全为 skipped → 0", "num"),
    ("start_ok", "应用启动", "未配 start_cmd 的轮次全为 skipped → 0", "num"),
    ("ready_ok", "业务就绪", "未配置就绪探针的轮次全为 skipped → 0", "num"),
    ("create_mount_ok", "create→挂载完成 成功台数", "create 与挂载都 ok", "num"),
    ("create_ready_ok", "create→业务就绪 成功台数", "create 与就绪都 ok", "num"),
    ("pause_attempted", "pause 下发", "= create 成功台数", "num"),
    ("pause_ok", "pause 成功", "", "num"),
    ("connect_attempted", "connect 下发", "= pause 成功台数", "num"),
    ("connect_ok", "connect 成功", "", "num"),
    ("resume_mount_ok", "恢复后挂载命中", "", "num"),
    ("resume_start_ok", "恢复后应用启动", "内存快照恢复默认跳过 → 0", "num"),
    ("resume_ready_ok", "恢复后业务就绪", "", "num"),
    ("connect_mount_ok", "connect→挂载完成 成功台数", "connect 与恢复后挂载都 ok", "num"),
    ("connect_ready_ok", "connect→业务就绪 成功台数", "connect 与恢复后就绪都 ok", "num"),
    ("kill_attempted", "kill 下发", "= create 成功台数", "num"),
    ("kill_ok", "kill 成功", "含 not_found（kill 时已不存在）", "num"),
    ("create_rate", "create 成功率（%）", "create 成功 ÷ 计划台数", "dec2"),
    ("pause_rate", "pause 成功率（%）", "pause 成功 ÷ pause 下发", "dec2"),
    ("connect_rate", "connect 成功率（%）", "connect 成功 ÷ connect 下发", "dec2"),
    ("kill_rate", "kill 成功率（%）", "kill 成功 ÷ kill 下发", "dec2"),
]


def percentile(vals, p):
    vals = sorted(vals)
    k = (len(vals) - 1) * p / 100.0
    f = int(k)
    c = min(f + 1, len(vals) - 1)
    return vals[f] if f == c else vals[f] + (vals[c] - vals[f]) * (k - f)


def stat(vals):
    vals = sorted(vals)
    if not vals:
        return None
    return {"n": len(vals), "min": vals[0], "p50": percentile(vals, 50), "p75": percentile(vals, 75),
            "p90": percentile(vals, 90), "p95": percentile(vals, 95), "p99": percentile(vals, 99),
            "max": vals[-1], "mean": st.mean(vals)}


def load_rows(path):
    with io.open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def load_meta(meta_path):
    if meta_path and os.path.exists(meta_path):
        with io.open(meta_path, encoding="utf-8") as f:
            return json.load(f)
    return {}


def hms(ts):
    return time.strftime("%H:%M:%S", time.localtime(ts)) + f".{int((ts % 1) * 1000):03d}" if ts else ""


def _f(s):
    return float(s) if s not in (None, "") else 0.0


# ── 数据模型 ─────────────────────────────────────────────────
def pivot(rows):
    """CSV 长表 → OrderedDict{round: OrderedDict{idx: rec}}（按轮、序号排序）。
    rec 与 bench 内存结构一致：ops[op] = {issue, ret, status, detail, sched, late, batch}；skipped 行 issue=ret=0。"""
    by = OrderedDict()
    for r in rows:
        rn, idx = int(float(r["round"])), int(float(r["idx"]))
        recs_r = by.setdefault(rn, OrderedDict())
        rec = recs_r.get(idx)
        if rec is None:
            rec = recs_r[idx] = {"round": rn, "image": r.get("image", ""), "ref": r.get("ref", ""),
                                 "qps": int(float(r["qps"])), "idx": idx, "sid": "", "ops": {}}
        if r.get("sid") and r["sid"] != "-" and not rec["sid"]:
            rec["sid"] = r["sid"]
        lat = r.get("late_ms")
        rec["ops"][r["op"]] = {"issue": _f(r.get("issue_ts")), "ret": _f(r.get("ret_ts")),
                               "status": r.get("status", ""), "detail": r.get("detail", "") or "",
                               "sched": _f(r.get("sched_ts")),
                               "late": float(lat) if lat not in (None, "") else None,
                               "batch": r.get("batch", "")}
    return OrderedDict((rn, OrderedDict(sorted(recs_r.items()))) for rn, recs_r in by.items())


def attempted(rec, op):
    """该台该阶段是否真的下发过（skipped 行不算）。"""
    t = rec["ops"].get(op)
    return bool(t) and not t["status"].startswith("skipped") and t["issue"] > 0


def metric(rec, key):
    """该台该指标的成功值（秒）；失败/超时/缺失/skipped → None。rec 可为 bench 内存 rec 或 pivot 结果。"""
    m = METRIC_BY_KEY[key]
    if m[2] is None:
        t = rec["ops"].get(key)
        return (t["ret"] - t["issue"]) if t and t["status"] == "ok" else None
    a, b = (rec["ops"].get(o) for o in m[2])
    if a and b and a["status"] == "ok" and b["status"] == "ok":
        return b["ret"] - a["issue"]
    return None


def summarize(recs, sla=3.0, assessed=False):
    """一轮的统计：各指标分位 + 考核判定 + 台数/成功率 + 失败与跳过计数 + 发令延迟。
    recs = 该轮全部台的 rec 列表（bench 内存 rec 或 pivot 结果）。"""
    out = {"n": len(recs), "metrics": {}, "judge": {}, "counts": {}, "rates": {},
           "fail": Counter(), "skipped": Counter(), "late": {}, "sla": sla, "assessed": bool(assessed)}
    for key, _, _, _, is_assess in METRICS:
        s = out["metrics"][key] = stat([v for v in (metric(r, key) for r in recs) if v is not None])
        if is_assess:
            p90 = s["p90"] if s else None
            out["judge"][key] = {"p90": p90, "pass": (p90 <= sla) if p90 is not None else None,
                                 "assessed": bool(assessed), "sla": sla}
    c = out["counts"]
    n = len(recs)
    c["planned"] = n
    for op in OPS:
        c[op + "_attempted"] = sum(1 for r in recs if attempted(r, op))
        c[op + "_ok"] = sum(1 for r in recs if metric(r, op) is not None)
    for key in ("create_mount", "create_start", "create_ready", "connect_mount", "connect_start", "connect_ready"):
        c[key + "_ok"] = sum(1 for r in recs if metric(r, key) is not None)
    rt = out["rates"]
    rt["create_rate"] = c["create_ok"] / n * 100 if n else 0.0
    rt["pause_rate"] = c["pause_ok"] / c["pause_attempted"] * 100 if c["pause_attempted"] else 0.0
    rt["connect_rate"] = c["connect_ok"] / c["connect_attempted"] * 100 if c["connect_attempted"] else 0.0
    rt["kill_rate"] = c["kill_ok"] / c["kill_attempted"] * 100 if c["kill_attempted"] else 0.0
    for r in recs:
        for op, t in r["ops"].items():
            if t["status"] == "ok":
                continue
            if t["status"].startswith("skipped"):
                out["skipped"][f"{op}:{t['status'][8:-1]}"] += 1
            else:
                out["fail"][f"{op}:{t['status']}"] += 1
    for op in ("create", "connect", "pause", "kill"):
        out["late"][op] = issue_stats(recs, op)["late_ms"]
    return out


def issue_stats(recs, op):
    """某定速/批量相的下发节奏（与 bench _issue_stats 同形）：下发数 / 首末下发时刻 / 实际 QPS / 发令延迟分位。"""
    ts = [r["ops"][op]["issue"] for r in recs if attempted(r, op)]
    lates = [r["ops"][op]["late"] for r in recs
             if op in r["ops"] and r["ops"][op]["late"] is not None]
    q = round((len(ts) - 1) / (max(ts) - min(ts)), 2) if len(ts) > 1 and max(ts) > min(ts) else None
    return {"issued": len(ts), "first_issue": min(ts) if ts else None, "last_issue": max(ts) if ts else None,
            "qps_actual": q, "late_ms": stat(lates)}


def batches_of(recs, op):
    """pause/kill 逐批：按 CSV 的 batch 列分组 → 计划时刻 / 实际下发最早最晚 / 下发延迟 max / 成功数 / 分位。"""
    groups = OrderedDict()
    for x in recs:
        t = x["ops"].get(op)
        if t and t["batch"] not in ("", None) and not t["status"].startswith("skipped"):
            groups.setdefault(int(t["batch"]), []).append(t)
    out = []
    for b in sorted(groups):
        ts_ = groups[b]
        iss = [t["issue"] for t in ts_]
        scheds = [t["sched"] for t in ts_ if t["sched"]]
        lat = sorted(t["ret"] - t["issue"] for t in ts_ if t["status"] == "ok")
        out.append({"batch": b, "sched": min(scheds) if scheds else None, "n": len(ts_), "issued": len(iss),
                    "first_issue": min(iss), "last_issue": max(iss),
                    "late_ms_max": round((max(iss) - min(scheds)) * 1000, 1) if scheds else None,
                    "ok": len(lat), "p50": round(percentile(lat, 50), 3) if lat else None,
                    "p90": round(percentile(lat, 90), 3) if lat else None,
                    "max": round(lat[-1], 3) if lat else None})
    return out


def rounds_info(by_round, meta):
    """轮次列表（顺序以 meta.plan 为准，CSV 里多出的轮追加在后）：
    [{round, image, ref, qps, assessed, label, recs, meta}]。"""
    p = meta.get("params") or {}
    assess_qps = int(p.get("assess_qps") or PHASE_ASSESS_QPS)
    plan = {int(x["round"]): x for x in (meta.get("plan") or [])}
    rmeta = {int(x["round"]): x for x in (meta.get("rounds") or [])}
    order = list(plan.keys()) + [rn for rn in by_round if rn not in plan]
    if not order:
        order = list(by_round.keys())
    out = []
    for rn in order:
        recs = list(by_round.get(rn, {}).values())
        first = recs[0] if recs else {}
        pm, rm = plan.get(rn, {}), rmeta.get(rn, {})
        qps = int(rm.get("qps") or pm.get("qps") or first.get("qps") or 0)
        image = rm.get("image") or pm.get("image") or first.get("image") or ""
        ref = rm.get("ref") or pm.get("ref") or first.get("ref") or ""
        assessed = bool(rm.get("assessed", qps == assess_qps))
        out.append({"round": rn, "image": image, "ref": ref, "qps": qps, "assessed": assessed,
                    "label": f"R{rn} {image}\nQPS {qps}" + ("★" if assessed else ""),
                    "recs": recs, "meta": rm})
    return out


# ── 控制台摘要（bench 的 TXT 报告也用） ──────────────────────────
def _p(s, k, nd=3):
    return round(s[k], nd) if s else "—"


def _cnt(items):
    return "、".join(f"{k}×{v}" for k, v in Counter(items).most_common()) or "无"


def fmt_judge(j):
    if not j or j.get("p90") is None:
        return "—（无成功样本）"
    ok_ = j["pass"]
    return (f"{'达标' if ok_ else '未达标'} p90 {j['p90']:.3f}s {'≤' if ok_ else '>'} {j['sla']:g}s"
            f"（{'考核' if j.get('assessed') else '参考'}）")


def round_lines(rm):
    """一轮的 TXT 汇总行（bench 轮末打印；rm = _phase_round 返回的 meta，含 summary）。"""
    s = rm.get("summary") or summarize([], rm.get("sla", 3.0), rm.get("assessed"))
    sla = s.get("sla", 3.0)
    out = [f"── 第 {rm.get('round')}/{rm.get('n_rounds')} 轮汇总：{rm.get('image')}（{rm.get('ref')}）× "
           f"{rm.get('qps')} QPS × {rm.get('total')} 台" + ("【考核轮】" if rm.get("assessed") else "")
           + f"  墙钟 {rm.get('wall_s', 0):.1f}s ──",
           f"{'指标':<14}{'n':>6}{'P50':>9}{'P90':>9}{'P99':>9}{'P100':>9}  p90≤{sla:g}s"]
    for key, name, _, _, is_a in METRICS:
        m = s["metrics"][key]
        if key in OPTIONAL_KEYS and not m:
            continue
        line = f"{name:<14}{(m['n'] if m else 0):>6}"
        for k in ("p50", "p90", "p99", "max"):
            line += f"{_p(m, k):>9}"
        if is_a:
            line += "  " + fmt_judge(s["judge"].get(key))
        elif m:
            line += f"  参考 p90 {m['p90']:.3f}s（{'≤' if m['p90'] <= sla else '>'} {sla:g}s）"
        out.append(line)
    c, rt = s["counts"], s["rates"]
    out.append(f"台数/成功率：create {c['create_ok']}/{c['planned']}（{rt['create_rate']:.2f}%）  "
               f"echo ok {c['echo_ok']}  挂载 {c['mount_ok']}  启动 {c.get('start_ok', 0)}  就绪 {c['ready_ok']}  "
               f"create→挂载完成 {c['create_mount_ok']}  create→业务就绪 {c['create_ready_ok']}")
    out.append(f"　　　　　　pause {c['pause_ok']}/{c['pause_attempted']}（{rt['pause_rate']:.2f}%）  "
               f"connect {c['connect_ok']}/{c['connect_attempted']}（{rt['connect_rate']:.2f}%）  "
               f"connect→挂载完成 {c['connect_mount_ok']}  connect→业务就绪 {c['connect_ready_ok']}  "
               f"kill {c['kill_ok']}/{c['kill_attempted']}（{rt['kill_rate']:.2f}%）")
    parts = []
    for op in ("create", "connect", "pause", "kill"):
        ph = ((rm.get("phases") or {}).get(op) or {})
        iss = ph.get("issued")
        if not iss:
            continue
        lm = iss.get("late_ms") or {}
        if op in ("create", "connect"):
            parts.append(f"{op} 下发 {iss.get('issued', '—')} 台 实际 {iss.get('qps_actual') or '—'} QPS "
                         f"发令延迟 p99 {lm.get('p99', '—')}ms")
        else:
            parts.append(f"{op} {ph.get('n_batches', '—')} 批×{ph.get('batch_size', '—')}/"
                         f"{ph.get('batch_interval', '—')}s（{ph.get('batch_mode', '')}） "
                         f"下发 {iss.get('issued', '—')} 批延迟 max {lm.get('max', '—')}ms")
    out.append("节奏：" + "；".join(parts))
    out.append(f"失败/其他：{_cnt(s['fail'])}")
    if s["skipped"]:
        out.append("跳过（未执行及原因）：" + _cnt(s["skipped"]))
    if rm.get("swept"):
        out.append(f"轮末补杀成功 {len(rm['swept'])} 台 → kill 最终成功 "
                   f"{c['kill_ok'] + len(rm['swept'])}/{c['kill_attempted']}"
                   f"（批量 kill 成功率 {rt['kill_rate']:.2f}% 不含补杀）")
    if rm.get("leaked"):
        out.append(f"⚠ 泄漏 {len(rm['leaked'])} 台（TTL 兜底）: "
                   + ", ".join(x[:8] for x in rm["leaked"][:20]))
    lag = rm.get("lag_ms") or {}
    if lag:
        out.append(f"发令器事件循环延迟：p99 {lag.get('p99')}ms / max {lag.get('max')}ms")
    return out


def summary_lines(csv_path, meta_path=None):
    """全程（6 轮）汇总表：关键指标每轮 n/P50/P90/P99/P100 + 成功率 + 考核结论 + 失败合计 + 发令器。"""
    meta = load_meta(meta_path)
    p = meta.get("params") or {}
    sla = float(p.get("sla") or 3.0)
    assess_qps = int(p.get("assess_qps") or PHASE_ASSESS_QPS)
    rounds = rounds_info(pivot(load_rows(csv_path)), meta)
    if not rounds:
        return ["\n分相串行全程汇总：CSV 无数据"]
    sums = [summarize(R["recs"], sla, R["assessed"]) for R in rounds]
    lab = [f"R{R['round']} {R['image'][:8]} q{R['qps']}" + ("★" if R["assessed"] else "") for R in rounds]
    W = 32
    out = [f"\n分相串行全程汇总（{len(rounds)} 轮；每格 n P50/P90/P99/P100，单位 s；"
           f"SLA p90≤{sla:g}s，★ = 考核轮 QPS {assess_qps}，✗ = 考核项未达标）",
           f"{'指标':<14}" + "".join(f"{x:>{W}}" for x in lab)]
    for key in KEY_METRICS:
        line = f"{METRIC_BY_KEY[key][1]:<14}"
        for s in sums:
            m = s["metrics"][key]
            if m:
                j = s["judge"].get(key)
                flag = "✗" if (j and j["assessed"] and j["pass"] is False) else " "
                line += f"{flag}{m['n']} {m['p50']:.3f}/{m['p90']:.3f}/{m['p99']:.3f}/{m['max']:.3f}".rjust(W)
            else:
                line += "—".rjust(W)
        out.append(line)
    for key, name in [("create_rate", "create 成功率%"), ("pause_rate", "pause 成功率%"),
                      ("connect_rate", "connect 成功率%"), ("kill_rate", "kill 成功率%"),
                      ("kill_ok", "kill 成功台数")]:
        line = f"{name:<14}"
        for s in sums:
            v = s["counts"][key] if key == "kill_ok" else f"{s['rates'][key]:.2f}"
            line += f"{v}".rjust(W)
        out.append(line)
    out.append(f"── 考核结论（p90 ≤ {sla:g}s；★ 考核轮判定，其他轮参考）{'':<2}"
               + "".join(f"{x:>{W}}" for x in lab))
    for key in ASSESS_KEYS:
        line = f"{METRIC_BY_KEY[key][1]:<14}"
        for s in sums:
            j = s["judge"].get(key)
            if j and j.get("p90") is not None:
                line += f"{'达标' if j['pass'] else '未达标'} p90 {j['p90']:.3f}".rjust(W)
            else:
                line += "—".rjust(W)
        out.append(line)
    fails = Counter()
    skips = Counter()
    for s in sums:
        fails.update(s["fail"])
        skips.update(s["skipped"])
    out.append(f"失败/其他（全程合计）：{_cnt(fails)}")
    if skips:
        out.append(f"跳过（全程合计）：{_cnt(skips)}")
    leaked = meta.get("leaked") or []
    if leaked:
        out.append(f"⚠ 全程泄漏 {len(leaked)} 台（TTL 兜底）: " + ", ".join(x[:8] for x in leaked[:20]))
    lag = meta.get("lag_ms") or {}
    if lag:
        out.append(f"发令器事件循环延迟：p99 {lag.get('p99')}ms / max {lag.get('max')}ms"
                   + ("  ⚠ 发令器可能饱和，读数含客户端排队" if (lag.get("p99") or 0) > 50 else "  （未饱和）"))
    return out


# ── 样式（沿用 make_excel.py / load_excel.py 配色） ───────────────
F_HEAD = F_TXT = F_TXT_B = F_TITLE = None
FILL_HEAD = FILL_KEY = FILL_GRP = FILL_ALT = FILL_E2E = FILL_BAD = FILL_TOT = FILL_OK = None
BORDER = CENTER = LEFT = None
NUMFMT = "0.000"


def _init_styles():
    global F_HEAD, F_TXT, F_TXT_B, F_TITLE, FILL_HEAD, FILL_KEY, FILL_GRP, FILL_ALT
    global FILL_E2E, FILL_BAD, FILL_TOT, FILL_OK, BORDER, CENTER, LEFT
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
    FILL_OK = PatternFill("solid", fgColor="E6F4EA")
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


CUM_LABEL = {"create_mount": "create→挂载完成", "create_start": "create→应用启动", "create_ready": "create→业务就绪",
             "connect_mount": "connect→挂载完成", "connect_start": "connect→应用启动", "connect_ready": "connect→业务就绪"}


def _ph(R, op):
    """轮 meta 里某相的节奏信息（phases[op]）；无 meta 时为空 dict。"""
    return ((R.get("meta") or {}).get("phases") or {}).get(op) or {}


def _issued(R, op):
    return _ph(R, op).get("issued") or issue_stats(R["recs"], op)


# ── Excel ─────────────────────────────────────────────────────
def build(csv_path, meta_path=None, out=None):
    from openpyxl import Workbook
    _init_styles()
    rows = load_rows(csv_path)
    meta = load_meta(meta_path)
    p = meta.get("params") or {}
    sla = float(p.get("sla") or 3.0)
    assess_qps = int(p.get("assess_qps") or PHASE_ASSESS_QPS)
    rounds = rounds_info(pivot(rows), meta)
    if not rounds:
        raise SystemExit("CSV 里没有可用数据")
    sums = [summarize(R["recs"], sla, R["assessed"]) for R in rounds]
    NR = len(rounds)
    ncol = 2 + 5 * NR
    images = meta.get("images") or [{"name": R["image"], "ref": R["ref"]} for R in rounds]
    total = int(p.get("total") or len(rounds[0]["recs"]))
    lag = meta.get("lag_ms") or {}
    bs, iv = p.get("batch_size"), p.get("batch_interval")
    rate_min = (float(bs) / float(iv) * 60) if bs and iv else 0.0

    wb = Workbook()
    ws = wb.active
    ws.title = "汇总"
    ws.sheet_view.showGridLines = False
    set_widths(ws, [30, 44] + [6, 9, 9, 9, 9] * NR)

    def head2(r0, first_cols):
        """二～四节的表头：[指标, 说明] + 每轮 1 列。"""
        for c, h in enumerate(first_cols, 1):
            cell(ws, r0, c, h, F_HEAD, FILL_HEAD, CENTER)
        for j, R in enumerate(rounds):
            cell(ws, r0, 3 + j, R["label"], F_HEAD, FILL_KEY if R["assessed"] else FILL_HEAD, CENTER)
        for c in range(3 + NR, ncol + 1):
            cell(ws, r0, c, None, F_HEAD, FILL_HEAD)
        ws.row_dimensions[r0].height = 30
        return r0 + 1

    def kv_row(r, name, note, fn, fmt_=None, bold=False):
        """四节的一行：fn(R, s) → 数值/文本/None（None → —）。"""
        cell(ws, r, 1, name, F_TXT_B if bold else F_TXT)
        cell(ws, r, 2, note, F_TXT)
        for j, R in enumerate(rounds):
            v = fn(R, sums[j])
            if v is None:
                v = "—"
            if isinstance(v, float):
                v = round(v, 3)
            is_num = isinstance(v, (int, float)) and not isinstance(v, bool)
            cell(ws, r, 3 + j, v, F_TXT_B if bold else F_TXT, FILL_ALT if j % 2 else None,
                 CENTER if (is_num or len(str(v)) <= 14) else LEFT, fmt_ if is_num else None)
        for c in range(3 + NR, ncol + 1):
            cell(ws, r, c, None)
        return r + 1

    # ── 标题与测试信息 ──
    r = 1
    wide(ws, r, f"AgentSphere 沙箱生命周期分相串行｜{len(images)} 镜像 × QPS {p.get('qps_list', '?')} = "
                f"{NR} 轮 × {total} 台｜每轮 create → pause → connect → kill", ncol, F_TITLE)
    r += 1
    info = [
        ("测试时间", f"{meta.get('run_at', '')}（服务器本地时间）"),
        ("执行命令", meta.get("cmd", "")),
        ("测试模型", f"每轮 create → pause → connect → kill 四相串行，前相全部完成再间隔 {p.get('phase_gap', '?')}s；"
                     f"create/connect 按该轮 QPS 开环定速下发 {total} 台；pause/kill 一次 {bs} 台、间隔 {iv}s"
                     f"（{p.get('batch_mode', '')} 环），所有轮节奏相同"),
        ("镜像", "｜".join(f"{im.get('name')}={im.get('ref')}（挂载 {im.get('mount') or '—'}；"
                          f"就绪探针 {im.get('health_cmd') or im.get('health') or '—'}；"
                          f"初始化 {'init_cmd 已配' if im.get('init_cmd') else '—'}；"
                          f"启动 {'start_cmd 已配（脚本后台拉起，存活探针 ' + (im.get('live') or '—') + '）' if im.get('start_cmd') else '模板自带'}）"
                          for im in images)),
        ("探针与判定", f"echo ok = exec `echo ok`；挂载 = 轮询 /proc/self/mountinfo 命中挂载点且 rw；"
                       f"启动 = 模板不带启动命令时脚本后台拉起 start_cmd，沙箱内 curl 存活探针（如 /healthz）返回 200 即应用进程已起；"
                       f"就绪 = 应用就绪：挂载命中后先执行 init_cmd 应用初始化（如 POST /internal/v1/runtime/init 启动 "
                       f"Codex，已配的镜像；耗时计入就绪段），再沙箱内 curl 就绪探针返回 200（轮询间隔 {p.get('probe_interval', '?')}s，"
                       f"单阶段超时 {p.get('ready_timeout', '?')}s）；pause keep_memory="
                       f"{p.get('pause_keep_memory', '?')}；pause 重试 {p.get('pause_retry', '?')} 次；"
                       f"kill 重试 {p.get('kill_retry', '?')} 次"),
        ("SLA", f"考核轮 = QPS {assess_qps} 的轮次（★）：create→挂载完成 / pause / connect→挂载完成 的 p90 对照 "
                f"{sla:g}s（绿 = 达标，红 = 未达标）；其他 QPS 轮同阈值仅作参考"),
        ("发令器", f"事件循环延迟 p99 {lag.get('p99', 0)}ms / max {lag.get('max', 0)}ms"
                  + ("（⚠ 发令器可能饱和，读数含客户端排队）" if (lag.get("p99") or 0) > 50 else "（未饱和）")),
    ]
    for k, v in info:
        cell(ws, r, 1, k, F_TXT_B, None, LEFT, border=False)
        cell(ws, r, 2, v, F_TXT, None, LEFT, border=False)
        for c in range(3, ncol + 1):
            cell(ws, r, c, None, F_TXT, None, LEFT, border=False)
        ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=ncol)
        r += 1
    if rate_min > 1000:
        wide(ws, r, f"⚠ pause/kill 批量节奏 {bs}/{iv}s ≈ {rate_min:.0f} 次/分钟，贴着账号级 pause+kill ≈1200 次/滚动分钟"
                    f"的配额边缘；大量 429 时改 --batch-interval 10 重跑", ncol, F_TXT_B, FILL_BAD, height=30)
        r += 1
    r += 1

    # ── 一、时延汇总 ──
    band(ws, r, "一、时延汇总（单位：秒；n = 成功台数；P100 = max；★ 考核项：p90 对照 SLA，绿 = 达标 红 = 未达标）",
         FILL_GRP, ncol)
    r += 1
    for c, h in enumerate(["指标", "口径"], 1):
        cell(ws, r, c, h, F_HEAD, FILL_HEAD, CENTER)
        cell(ws, r + 1, c, None, F_HEAD, FILL_HEAD, CENTER)
        ws.merge_cells(start_row=r, start_column=c, end_row=r + 1, end_column=c)
    for j, R in enumerate(rounds):
        c0 = 3 + j * 5
        fh = FILL_KEY if R["assessed"] else FILL_HEAD
        cell(ws, r, c0, R["label"], F_HEAD, fh, CENTER)
        for c in range(c0 + 1, c0 + 5):
            cell(ws, r, c, None, F_HEAD, fh, CENTER)
        ws.merge_cells(start_row=r, start_column=c0, end_row=r, end_column=c0 + 4)
        for k, h in enumerate(["n", "P50", "P90", "P99", "P100"]):
            cell(ws, r + 1, c0 + k, h, F_TXT_B, FILL_KEY if h != "n" else FILL_GRP, CENTER)
    ws.row_dimensions[r].height = 30
    ws.row_dimensions[r + 1].height = 20
    r += 2
    for i, (key, name, _, note, is_a) in enumerate(METRICS):
        if key in OPTIONAL_KEYS and not any(s["metrics"][key] for s in sums):
            continue
        font = F_TXT_B if is_a else F_TXT
        cell(ws, r, 1, ("★ " if is_a else "") + name, font)
        cell(ws, r, 2, note, F_TXT)
        for j, s in enumerate(sums):
            c0 = 3 + j * 5
            fill = FILL_E2E if is_a else (FILL_ALT if i % 2 else None)
            m = s["metrics"][key]
            if m:
                cell(ws, r, c0, m["n"], font, fill, CENTER, "0")
                for k, hk in enumerate(["p50", "p90", "p99", "max"]):
                    fl = fill
                    if hk == "p90" and is_a:
                        fl = FILL_OK if s["judge"][key]["pass"] else FILL_BAD
                    cell(ws, r, c0 + 1 + k, round(m[hk], 3), font, fl, CENTER, NUMFMT)
            else:
                for k in range(5):
                    cell(ws, r, c0 + k, "—", F_TXT, fill, CENTER)
        r += 1
    r += 1

    # ── 二、台数与成功率 ──
    band(ws, r, "二、台数与成功率（每轮 1 列；成功率分母 = 该操作实际下发台数，create 为计划台数）", FILL_GRP, ncol)
    r += 1
    r = head2(r, ["指标", "说明"])
    for key, name, note, kind in COUNT_ROWS:
        cell(ws, r, 1, name, F_TXT_B if kind == "dec2" else F_TXT)
        cell(ws, r, 2, note, F_TXT)
        for j, s in enumerate(sums):
            v = s["rates"][key] if kind == "dec2" else s["counts"][key]
            cell(ws, r, 3 + j, int(v) if kind == "num" else round(v, 2),
                 F_TXT_B if kind == "dec2" else F_TXT, FILL_ALT if j % 2 else None, CENTER,
                 "0" if kind == "num" else "0.00")
        for c in range(3 + NR, ncol + 1):
            cell(ws, r, c, None)
        r += 1
    r += 1
    band(ws, r, "失败/跳过（逐轮；失败按「台 × 阶段」计数，不进分位数；跳过 = 该阶段未执行及原因）", FILL_GRP, ncol)
    r += 1
    for R, s in zip(rounds, sums):
        tag = f"R{R['round']} {R['image']} q{R['qps']}"
        txt = f"{tag}  失败/其他：{_cnt(s['fail'])}"
        if s["skipped"]:
            txt += f"   跳过：{_cnt(s['skipped'])}"
        wide(ws, r, txt, ncol, F_TXT_B if s["fail"] else F_TXT, FILL_BAD if s["fail"] else None, height=30)
        r += 1
    r += 1

    # ── 三、考核结论 ──
    band(ws, r, f"三、考核结论（阈值 p90 ≤ {sla:g}s；考核轮 = QPS {assess_qps}，其他轮同阈值仅供参考）", FILL_GRP, ncol)
    r += 1
    r = head2(r, ["考核项", "口径"])
    for key in ASSESS_KEYS:
        cell(ws, r, 1, "★ " + METRIC_BY_KEY[key][1], F_TXT_B)
        cell(ws, r, 2, METRIC_BY_KEY[key][3], F_TXT)
        for j, s in enumerate(sums):
            j_, R = s["judge"][key], rounds[j]
            if j_["p90"] is None:
                txt, fl = "—（无成功样本）", FILL_BAD
            else:
                verdict = "达标" if j_["pass"] else "未达标"
                txt = (f"{verdict}：p90 {j_['p90']:.3f}s" if R["assessed"]
                       else f"参考 {verdict}：p90 {j_['p90']:.3f}s")
                fl = FILL_OK if j_["pass"] else FILL_BAD
            cell(ws, r, 3 + j, txt, F_TXT_B if R["assessed"] else F_TXT, fl, CENTER)
        for c in range(3 + NR, ncol + 1):
            cell(ws, r, c, None)
        r += 1
    r += 1

    # ── 四、节奏与发令器 ──
    band(ws, r, "四、节奏与发令器（开环定速 / 批量的实际达成；下发延迟 = 目标时刻 → 实际下发；尾部 = 末台下发 → 全部返回）",
         FILL_GRP, ncol)
    r += 1
    r = head2(r, ["项目", "说明"])

    def _span(R, op):
        iss = _issued(R, op)
        if iss.get("first_issue") and iss.get("last_issue"):
            return round(iss["last_issue"] - iss["first_issue"], 1)
        return None

    def _tail(R, op):
        ph = _ph(R, op)
        last = (ph.get("issued") or {}).get("last_issue")
        if ph.get("t_end") and last:
            return round(ph["t_end"] - last, 1)
        return None

    def _wall(R, _s):
        if R["meta"].get("wall_s") is not None:
            return R["meta"]["wall_s"]
        ts = [(t["issue"], t["ret"]) for x in R["recs"] for t in x["ops"].values() if t["issue"]]
        return round(max(b for _, b in ts) - min(a for a, _ in ts), 1) if ts else None

    def _nb(R, op):
        ph = _ph(R, op)
        return ph.get("n_batches") if ph else (len(batches_of(R["recs"], op)) or None)

    def _bmode(R, op):
        ph = _ph(R, op)
        if ph:
            return f"{ph.get('batch_size')} 台 / {ph.get('batch_interval')}s（{ph.get('batch_mode')} 环）"
        return f"{bs} 台 / {iv}s（{p.get('batch_mode', '')} 环）"

    def _lag(R, k):
        return (R["meta"].get("lag_ms") or {}).get(k)

    r = kv_row(r, "轮墙钟（s）", "本轮开始 → kill 相结束（含 3 个相间隔）", _wall, "0.0", bold=True)
    for op in ("create", "connect"):
        r = kv_row(r, f"{op} 下发台数", f"实际发出 {op} 的台数",
                   lambda R, s, op=op: _issued(R, op).get("issued"), "0")
        r = kv_row(r, f"{op} 下发跨度（s）", "首台下发 → 末台下发", lambda R, s, op=op: _span(R, op), "0.0")
        r = kv_row(r, f"{op} 实际 QPS", "（下发台数 − 1）÷ 下发跨度", lambda R, s, op=op: _issued(R, op).get("qps_actual"), "0.00")
        for k in ("p50", "p99", "max"):
            r = kv_row(r, f"{op} 发令延迟 {k}（ms）", "节拍器目标时刻 → 实际下发",
                       lambda R, s, op=op, k=k: (_issued(R, op).get("late_ms") or {}).get(k), "0.0")
        r = kv_row(r, f"{op} 尾部（s）", "末台下发 → 全部链路返回", lambda R, s, op=op: _tail(R, op), "0.0")
    for op in ("pause", "kill"):
        r = kv_row(r, f"{op} 批数", "", lambda R, s, op=op: _nb(R, op), "0")
        r = kv_row(r, f"{op} 批量节奏", "一次台数 / 间隔（open 开环不等上一批 / closed 闭环等）",
                   lambda R, s, op=op: _bmode(R, op))
        r = kv_row(r, f"{op} 下发台数", "", lambda R, s, op=op: _issued(R, op).get("issued"), "0")
        r = kv_row(r, f"{op} 下发跨度（s）", "首批下发 → 末批下发", lambda R, s, op=op: _span(R, op), "0.0")
        r = kv_row(r, f"{op} 批下发延迟 max（ms）", "批计划时刻 → 该批末台实际下发",
                   lambda R, s, op=op: (_issued(R, op).get("late_ms") or {}).get("max"), "0.0")
        r = kv_row(r, f"{op} 尾部（s）", "末台下发 → 全部返回", lambda R, s, op=op: _tail(R, op), "0.0")
    r = kv_row(r, "事件循环延迟 p99（ms）", "发令器自检；> 50 说明饱和、读数含客户端排队",
               lambda R, s: _lag(R, "p99"), "0.0")
    r = kv_row(r, "事件循环延迟 max（ms）", "", lambda R, s: _lag(R, "max"), "0.0")
    ws.freeze_panes = "C1"

    # ── 分轮明细 ──
    ws2 = wb.create_sheet("分轮明细")
    ws2.sheet_view.showGridLines = False
    heads2 = ["轮", "镜像", "镜像引用", "QPS", "考核", "指标", "口径", "n", "min", "P50", "P75", "P90", "P95",
              "P99", "P100", "mean", f"p90≤{sla:g}s"]
    set_widths(ws2, [5, 10, 30, 6, 6, 16, 44, 7] + [9] * 8 + [16])
    for c, h in enumerate(heads2, 1):
        cell(ws2, 1, c, h, F_HEAD, FILL_KEY if h in ("P50", "P90", "P99", "P100") else FILL_HEAD, CENTER)
    ws2.freeze_panes = "H2"
    r2 = 2
    for R, s in zip(rounds, sums):
        fill = FILL_ALT if R["round"] % 2 == 0 else None
        for key, name, _, note, is_a in METRICS:
            if key in OPTIONAL_KEYS and not any(s_["metrics"][key] for s_ in sums):
                continue
            f_, fl = (F_TXT_B, FILL_E2E) if is_a else (F_TXT, fill)
            vals = [R["round"], R["image"], R["ref"], R["qps"], "★" if R["assessed"] else "",
                    ("★ " if is_a else "") + name, note]
            for c, v in enumerate(vals, 1):
                cell(ws2, r2, c, v, f_, fl, CENTER if c in (1, 4, 5) else LEFT, "0" if c in (1, 4) else None)
            m = s["metrics"][key]
            c = 8
            if m:
                cell(ws2, r2, c, m["n"], f_, fl, CENTER, "0")
                for k in ("min", "p50", "p75", "p90", "p95", "p99", "max", "mean"):
                    c += 1
                    cell(ws2, r2, c, round(m[k], 3), f_, fl, CENTER, NUMFMT)
            else:
                for k in range(9):
                    cell(ws2, r2, c + k, "—", F_TXT, fl, CENTER)
                c += 8
            c += 1
            j_ = s["judge"].get(key)
            if j_:
                txt, fl2 = fmt_judge(j_), (FILL_OK if j_["pass"] else FILL_BAD) if j_["p90"] is not None else FILL_BAD
            elif m:
                txt, fl2 = f"参考 p90 {'≤' if m['p90'] <= sla else '>'} {sla:g}s", None
            else:
                txt, fl2 = "—", None
            cell(ws2, r2, c, txt, F_TXT_B if (j_ and R["assessed"]) else F_TXT, fl2, CENTER)
            r2 += 1

    # ── 逐台明细 ──
    ws3 = wb.create_sheet("逐台明细")
    ws3.sheet_view.showGridLines = False
    cols3 = []                          # (header, width, getter, kind)  kind: num | txt | sec

    def add(h, w, g, kind="txt"):
        cols3.append((h, w, g, kind))

    def _iss(op):
        return lambda x: hms(x["ops"][op]["issue"]) if op in x["ops"] and x["ops"][op]["issue"] else ""

    def _ret(op):
        return lambda x: hms(x["ops"][op]["ret"]) if op in x["ops"] and x["ops"][op]["ret"] else ""

    def _el(op):
        def g(x):
            t = x["ops"].get(op)
            if not t:
                return ""
            if t["status"] == "ok":
                return round(t["ret"] - t["issue"], 3)
            return "—" if t["status"].startswith("skipped") else t["status"]
        return g

    def _batch(op):
        def g(x):
            t = x["ops"].get(op)
            return int(t["batch"]) if t and t["batch"] not in ("", None) else ""
        return g

    def _cum(key):
        return lambda x: metric(x, key)

    def _result(x):
        bads = [f"{o}:{t['status']}" for o, t in x["ops"].items()
                if t["status"] != "ok" and not t["status"].startswith("skipped")]
        return "全部成功" if not bads else "；".join(bads)

    def _note(x):
        out = []
        for o, t in x["ops"].items():
            if t["status"].startswith("skipped"):
                why = t["status"][8:-1]
                if why not in ("未配置挂载点", "未配置就绪探针", "未配置启动命令", "内存快照恢复应用仍在"):
                    out.append(f"{o} 跳过:{why}")
            elif t["status"] != "ok":
                out.append(f"{o} {t['status']} {t['detail'][:60]}")
            elif t["detail"] and t["detail"] not in ("poll1", "attempt1"):
                out.append(f"{o} {t['detail']}")
        return "；".join(out)[:300]

    def _init_s(x):
        """就绪段里的应用初始化耗时（bench detail 前缀 `init 14.512s …`）；未配 init_cmd / 非 ok → 空。"""
        t = x["ops"].get("ready")
        d = (t["detail"] if t else "") or ""
        if t and t["status"] == "ok" and d.startswith("init ") and "s" in d[5:]:
            try:
                return float(d[5:].split("s", 1)[0])
            except ValueError:
                return None
        return None

    add("轮", 5, lambda x: x["round"], "num")
    add("镜像", 10, lambda x: x["image"])
    add("QPS", 6, lambda x: x["qps"], "num")
    add("序号", 7, lambda x: x["idx"], "num")
    add("sandbox_id", 36, lambda x: x["sid"] or "-")
    for op, lab, with_batch, cums in (
            ("create", "create", False, ()), ("echo", "echo ok", False, ()), ("mount", "挂载", False, ()),
            ("start", "启动", False, ("create_start",)),
            ("ready", "就绪", False, ("create_mount", "create_ready")), ("pause", "pause", True, ()),
            ("connect", "connect", False, ()), ("resume_echo", "echo ok(恢复)", False, ()),
            ("resume_mount", "挂载(恢复)", False, ()),
            ("resume_start", "启动(恢复)", False, ("connect_start",)),
            ("resume_ready", "就绪(恢复)", False, ("connect_mount", "connect_ready")), ("kill", "kill", True, ())):
        if with_batch:
            add(f"{lab} 批#", 6, _batch(op), "num")
        add(f"{lab} 下发", 13, _iss(op))
        add(f"{lab} 返回", 13, _ret(op))
        add(f"{lab} 耗时", 9, _el(op), "sec")
        if op == "ready":
            add("初始化耗时", 9, _init_s, "sec")
            add("py-server 就绪", 13, _ret("pyserver_health"))      # --pyserver-probe：8091 python-server /health 首次 200 时刻
            add("py-server 启动", 13, _ret("pyserver_start"))      # 进程启动时刻（沙箱时钟）
            add("py-server 启动→就绪", 9, _el("pyserver_ready"), "sec")
        for ck in cums:
            add(CUM_LABEL[ck], 11, _cum(ck), "sec")
    c_res, c_note = len(cols3) + 1, len(cols3) + 2
    add("结果", 26, _result)
    add("备注", 60, _note)
    set_widths(ws3, [c[1] for c in cols3])
    for c, (h, _, _, kind) in enumerate(cols3, 1):
        cell(ws3, 1, c, h, F_HEAD, FILL_KEY if (kind == "sec" or h == "sandbox_id") else FILL_HEAD, CENTER)
    ws3.freeze_panes = "F2"
    r3 = 2
    is_cum = [("→" in c[0]) for c in cols3]
    for R in rounds:
        for i, x in enumerate(R["recs"]):
            fill = FILL_ALT if i % 2 else None
            for c, (_, _, g, kind) in enumerate(cols3, 1):
                v = g(x)
                if kind == "sec":
                    if v is None or v == "":
                        cell(ws3, r3, c, "—" if v is None else "", F_TXT, fill, CENTER)
                    elif isinstance(v, float):
                        cell(ws3, r3, c, round(v, 3), F_TXT_B if is_cum[c - 1] else F_TXT,
                             FILL_E2E if is_cum[c - 1] else fill, CENTER, NUMFMT)
                    else:
                        cell(ws3, r3, c, v, F_TXT, FILL_BAD, CENTER)
                elif c == c_note:
                    cell(ws3, r3, c, v, F_TXT, fill)
                elif c == c_res:
                    cell(ws3, r3, c, v, F_TXT, None if v == "全部成功" else FILL_BAD)
                else:
                    cell(ws3, r3, c, v, F_TXT, fill, CENTER if c <= 5 or kind == "num" else LEFT,
                         "0" if (kind == "num" and v != "") else None)
            r3 += 1
    n_detail = r3 - 2

    # ── 各应用就绪（--app-probe：每个业务进程 create 下发 → 首次就绪；CSV op=app_<name>） ──
    APP_ORDER = ["python-server", "nginx", "nodejs-repl-server-22", "mcp-server-browser", "code-server", "jupyter",
                 "chrome-cdp", "tigervnc", "websocat", "nodejs-repl-server-20", "nodejs-repl-server-24", "log_tail",
                 "dbus", "fcitx5", "openbox", "autocutsel-clipboard", "autocutsel-primary", "agent-browser"]

    def _app_vals(recs):
        """{app: [create→就绪 秒, …]}（op=app_<name> 且 ok）"""
        d = OrderedDict()
        for x in recs:
            for op, t in x["ops"].items():
                if op.startswith("app_") and t["status"] == "ok" and t["issue"]:
                    d.setdefault(op[4:], []).append(t["ret"] - t["issue"])
        return d
    app_sets = [_app_vals(R["recs"]) for R in rounds]
    if any(app_sets):
        apps = [a for a in APP_ORDER if any(a in s_ for s_ in app_sets)]
        apps += sorted({a for s_ in app_sets for a in s_} - set(apps))
        wsA = wb.create_sheet("各应用就绪")
        wsA.sheet_view.showGridLines = False
        wsA["A1"] = "各业务进程 create 下发 → 首次就绪（单位 s；有端口的按 HTTP 应答、无端口的按 supervisord RUNNING；沙箱内 watcher 0.1s 粒度，沙箱时钟）"
        wsA["A1"].font = F_TITLE
        headsA = ["轮", "镜像", "QPS", "应用", "n", "P50", "P90", "P99", "P100", "最大值所在台 create→就绪"]
        set_widths(wsA, [5, 10, 6, 24, 7, 9, 9, 9, 9, 14])
        for c, h in enumerate(headsA, 1):
            cell(wsA, 3, c, h, F_HEAD, FILL_KEY if h in ("P50", "P90", "P99", "P100") else FILL_HEAD, CENTER)
        rA = 4
        for R, s_ in zip(rounds, app_sets):
            for a in apps:
                vals = s_.get(a) or []
                m = stat(vals)
                row = [R["round"], R["image"], R["qps"], a, m["n"] if m else 0]
                row += [round(m[k], 3) if m else "—" for k in ("p50", "p90", "p99", "max")]
                row.append("")
                for c, v in enumerate(row, 1):
                    cell(wsA, rA, c, v, F_TXT, FILL_ALT if rA % 2 == 0 else None, CENTER if c != 2 else LEFT,
                         NUMFMT if isinstance(v, float) else ("0" if isinstance(v, int) else None))
                rA += 1
        rA += 2
        cell(wsA, rA, 1, "逐台明细（每台一行，格内 = create 下发 → 该应用首次就绪，秒；空 = 该应用未记录到就绪）", F_TXT_B)
        rA += 1
        headsB = ["轮", "镜像", "QPS", "序号", "sandbox_id"] + apps
        for c, h in enumerate(headsB, 1):
            cell(wsA, rA, c, h, F_HEAD, FILL_HEAD, CENTER)
        wsA.row_dimensions[rA].height = 30
        rA += 1
        for R in rounds:
            for i, x in enumerate(R["recs"]):
                fill = FILL_ALT if i % 2 else None
                vals = [R["round"], R["image"], R["qps"], x["idx"], x["sid"] or "-"]
                for c, v in enumerate(vals, 1):
                    cell(wsA, rA, c, v, F_TXT, fill, LEFT if c in (2, 5) else CENTER)
                for j, a in enumerate(apps):
                    t = x["ops"].get("app_" + a)
                    v = round(t["ret"] - t["issue"], 3) if t and t["status"] == "ok" else None
                    cell(wsA, rA, 6 + j, v, F_TXT, fill, CENTER, NUMFMT if v is not None else None)
                rA += 1
        wsA.freeze_panes = "A4"

    # ── 批量节奏（pause / kill 逐批） ──
    ws4 = wb.create_sheet("批量节奏")
    ws4.sheet_view.showGridLines = False
    heads4 = ["轮", "镜像", "QPS", "相", "批#", "批内台数", "计划时刻", "实际下发 最早", "实际下发 最晚",
              "下发延迟 max(ms)", "实际下发", "成功", "P50", "P90", "P100"]
    set_widths(ws4, [5, 10, 6, 7, 6, 8, 13, 13, 13, 13, 9, 7, 9, 9, 9])
    for c, h in enumerate(heads4, 1):
        cell(ws4, 1, c, h, F_HEAD, FILL_KEY if h in ("P50", "P90", "P100") else FILL_HEAD, CENTER)
    ws4.freeze_panes = "F2"
    r4 = 2
    for R in rounds:
        for op in ("pause", "kill"):
            for i, b in enumerate(batches_of(R["recs"], op)):
                fill = FILL_ALT if i % 2 else None
                vals = [R["round"], R["image"], R["qps"], op, b["batch"], b["n"], hms(b["sched"]),
                        hms(b["first_issue"]), hms(b["last_issue"]), b["late_ms_max"], b["issued"], b["ok"],
                        b["p50"], b["p90"], b["max"]]
                for c, v in enumerate(vals, 1):
                    if v is None:
                        v = "—"
                    if isinstance(v, int) and not isinstance(v, bool):
                        fmt_ = "0"
                    elif isinstance(v, float):
                        v, fmt_ = round(v, 3), ("0.0" if c == 10 else NUMFMT)
                    else:
                        fmt_ = None
                    cell(ws4, r4, c, v, F_TXT, fill, LEFT if c == 2 else CENTER, fmt_)
                r4 += 1

    # ── 下发节奏（各相按墙钟秒） ──
    ws5 = wb.create_sheet("下发节奏")
    ws5.sheet_view.showGridLines = False
    heads5 = ["轮", "相", "t+（秒）", "计划（台/秒）", "实际下发", "该秒返回", "在途（累计下发−累计返回）"]
    set_widths(ws5, [5, 9, 10, 12, 10, 10, 24])
    for c, h in enumerate(heads5, 1):
        cell(ws5, 1, c, h, F_HEAD, FILL_HEAD, CENTER)
    ws5.freeze_panes = "D2"
    r5 = 2
    for R in rounds:
        for op in ("create", "connect", "pause", "kill"):
            ts_ = [(x["ops"][op]["issue"], x["ops"][op]["ret"]) for x in R["recs"] if attempted(x, op)]
            if not ts_:
                continue
            ph = _ph(R, op)
            base = ph.get("t0") or ph.get("t_start") or min(a for a, _ in ts_)
            horizon = max(int(max(t for _, t in ts_) - base), int(max(a for a, _ in ts_) - base)) + 1
            issued, done = [0] * (horizon + 1), [0] * (horizon + 1)
            for a, b in ts_:
                if 0 <= int(a - base) <= horizon:
                    issued[int(a - base)] += 1
                if 0 <= int(b - base) <= horizon:
                    done[int(b - base)] += 1
            planned = R["qps"] if op in ("create", "connect") else (round(float(bs) / float(iv), 1) if bs and iv else 0)
            inflight = 0
            for s0 in range(horizon + 1):
                inflight += issued[s0] - done[s0]
                fill = FILL_ALT if s0 % 2 else None
                for c, v in enumerate([R["round"], op, s0, planned, issued[s0], done[s0], inflight], 1):
                    cell(ws5, r5, c, v, F_TXT, fill, CENTER, "0.0" if c == 4 and isinstance(v, float) else "0")
                r5 += 1
    wide(ws5, r5 + 1, "按墙钟秒统计：实际下发 = 该秒内发出该操作的台数；该秒返回 = 该秒内该操作返回的台数"
                      "（create/connect 相含后续 echo/挂载/就绪链路，返回时刻 = connect/create 调用返回）；"
                      "在途 = 累计下发 − 累计返回。t+ 以该相首个下发时刻（有 meta 时为 T0）为 0。", 7, height=48)

    # ── 错误明细（所有非 ok、非 skipped 的阶段行，含平台/SDK 返回的原始信息；与 *.errors.csv 同源）──
    errs = [r for r in rows if r.get("status") and r["status"] != "ok" and not str(r["status"]).startswith("skipped")]
    wse = wb.create_sheet("错误明细")
    wse.sheet_view.showGridLines = False
    he = ["轮", "镜像", "QPS", "序号", "sandbox_id", "阶段", "下发时刻", "返回时刻", "耗时(s)", "状态", "详细信息（返回信息）", "批#"]
    set_widths(wse, [5, 12, 6, 7, 36, 16, 13, 13, 9, 22, 90, 6])
    for c, h in enumerate(he, 1):
        cell(wse, 1, c, h, F_HEAD, FILL_BAD if c == 11 else FILL_HEAD, CENTER)
    wse.freeze_panes = "F2"
    re_ = 2
    for r in errs:
        for c, v in enumerate([int(float(r["round"])), r.get("image", ""), int(float(r["qps"])), int(float(r["idx"])),
                               r.get("sid", ""), OP_NAME.get(r["op"], r["op"]),
                               hms(float(r["issue_ts"])) if r.get("issue_ts") else "",
                               hms(float(r["ret_ts"])) if r.get("ret_ts") else "",
                               round(float(r["ret_ts"]) - float(r["issue_ts"]), 3) if r.get("issue_ts") and r.get("ret_ts") else "",
                               r["status"], r.get("detail", ""), r.get("batch", "")], 1):
            cell(wse, re_, c, v, F_TXT, None, CENTER if c not in (6, 11) else LEFT)
        re_ += 1
    if not errs:
        wide(wse, 2, "无报错", 12)

    # ── 口径说明 ──
    ws6 = wb.create_sheet("口径说明")
    ws6.sheet_view.showGridLines = False
    set_widths(ws6, [130])
    notes6 = [
        "0. aio 专用列（--pyserver-probe / --app-probe）：create→py-server就绪 = create 下发 → 8091 python-server /health 首次 200（CSV op=pyserver_health）；"
        "pyserver_start / pyserver_ready = python-server 进程启动时刻（沙箱内 /proc/<pid>/stat，沙箱时钟）及其到 /health 首次 200 的耗时——热快照里进程是快照打之前起的，"
        "该耗时反映原始实例，不是本次 create 之后；app_<name> 行 = create 下发 → 该业务进程首次就绪（沙箱内 watcher 0.1s 粒度：有端口按 HTTP 应答、无端口按 supervisord RUNNING），"
        "「各应用就绪」sheet 按应用出 n/P50/P90/P99/P100 与逐台明细。",
        "1. 样本筛选：仅 status=ok 的样本参与分位数；失败/超时单独计数（「二、台数与成功率」与逐台明细）。"
        "skipped(原因) = 该台该阶段未执行（前序阶段失败 / pause 未成功 / 未配置挂载点、启动命令或就绪探针 / 内存快照恢复后应用仍在）。"
        "分位数 = 排序后按 (n-1)×p/100 线性插值（与 bench 控制台同法），P100 = 最大值。",
        "2. 阶段耗时 = 该阶段 ret_ts − issue_ts：issue = SDK 调用发出前最后一个打点，ret = 成功返回后第一个打点"
        "（time.time() 墙钟，逐台明细里为 HH:MM:SS.mmm）。create：下发 → 返回 sandbox_id；"
        "echo ok：create 返回即下发（中间无 await）→ 首条 `echo ok` 跑通，含失败重试与轮询间隔；"
        "挂载：echo ok 返回 → /proc/self/mountinfo 首次出现该挂载点且选项含 rw（不含 ro）的时刻，"
        "分辨率 ≤ 一个轮询间隔 + 命令耗时；应用启动：模板不带启动命令时，脚本把 start_cmd 写成脚本在沙箱内 setsid nohup 后台拉起"
        "（issue = 下发拉起命令前，备注列记 spawn 耗时）→ 沙箱内 curl 存活探针（如 /healthz）首次返回 200；"
        "业务就绪 = 应用就绪：挂载命中 → （镜像配了 init_cmd 时先同步执行应用初始化，"
        "如 POST /internal/v1/runtime/init 启动 Codex，耗时计入本段，备注列记 init 耗时与结果）→ 沙箱内 curl 就绪探针"
        "（如 /readyz）首次返回 200（或 --health-cmd 退出码 0）。",
        "3. 累计口径（逐台相减后取分位，不是分位数相加）：create→挂载完成 = 挂载命中时刻 − create 下发时刻；"
        "create→应用启动 = 存活探针首次 200 − create 下发；create→业务就绪 = 就绪探针首次 200 − create 下发（含拉起与初始化）；"
        "connect→挂载完成 / connect→业务就绪 同理以 connect 下发为锚点。"
        "两段都 ok 才计入。",
        "4. 考核：★ 项 = create→挂载完成 / pause / connect→挂载完成；考核轮 = QPS 100（PHASE_ASSESS_QPS）的轮次，"
        f"p90 对照 --sla（本次 {sla:g}s）；其他 QPS 轮同阈值仅作参考。逐台明细的「结果」= 全部阶段 ok（配置性跳过不算失败）。",
        "5. 测试模型：每轮 create → pause → connect → kill 四相串行，前相全部台返回后间隔 --phase-gap 再进下一相；"
        "create/connect 由开环节拍器按该轮 QPS 等间隔下发（目标时刻 = T0 + i/qps，与上一台是否完成无关）；"
        "pause/kill 一次 --batch-size 台、每 --batch-interval 秒一批（--batch-mode open 开环不等上一批 / closed 闭环等），"
        "所有轮节奏相同。",
        "6. pause：按 sid 静态调用（keep_memory 默认 True = 保留内存快照；--pause-drop-memory 则冷启动恢复），"
        f"失败重试 --pause-retry 次（0.5s 间隔，等待计入耗时）；connect：对 paused 沙箱 connect 即 resume，返回会话即成功；"
        f"kill：被拒（账号级 429）按指数退避重试 --kill-retry 次，等待计入 kill 耗时（detail 记 attemptN）；"
        "not_found = kill 时已不存在，按成功计；仍失败的轮末补杀，再失败由沙箱 TTL 兜底（不计入成功率）。",
        "7. 「下发节奏」sheet：按墙钟秒统计各相的实际下发 / 返回台数与在途（累计下发 − 累计返回）；"
        "「批量节奏」sheet：pause/kill 每批的计划时刻、实际下发最早/最晚、下发延迟（目标 → 实际）max、成功数与分位。",
        "8. 已知平台约束：账号级 pause+kill ≈1200 次/滚动分钟配额（100 台/5s = 1200 次/分钟贴边；"
        "大量 429 时改 --batch-interval 10）；同快照 `too many inflight pausing` 429 只落在部分快照。",
    ]
    for i, t in enumerate(notes6):
        wide(ws6, 1 + i, t, 1, height=48)

    if out is None:
        out = os.path.splitext(csv_path)[0] + ".xlsx"
    if os.path.isdir(out):
        out = os.path.join(out, os.path.splitext(os.path.basename(csv_path))[0] + ".xlsx")
    wb.save(out)
    return out, n_detail


def main():
    ap = argparse.ArgumentParser(description="phase CSV -> Excel（分相串行：各轮分位 + 逐台时刻 + 批量/下发节奏）")
    ap.add_argument("--csv", required=True)
    ap.add_argument("--meta", default=None, help="同名 .meta.json（轮次计划/各相节奏/发令器状态）")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    for ln in summary_lines(a.csv, a.meta):
        print(ln)
    out, n = build(a.csv, a.meta, a.out)
    print(f"OK detail rows = {n}")
    print(f"OK written: {out}")


if __name__ == "__main__":
    main()
