# -*- coding: utf-8 -*-
"""
AgentSphere 沙箱生命周期管理操作批量计时
════════════════════════════════════════════════════════════════
精准统计每台沙箱的管理操作耗时（默认串行口径 = 纯执行耗时，不含下发队列）：

  create → create_verify(echo) → pause → 状态核实(paused) → resume(connect)
        → resume_verify(echo核实) → restart(平台无此接口则标 UNSUPPORTED) → update_timeout
        (set_timeout 把 TTL 延长 60s，覆盖平台 updated 事件) → kill(主动销毁参照)

外加 TTL 自动销毁观察：M 台 timeout=T 的沙箱，双确认轮询测
「计划到期 → 观察到死亡」的回收延迟（含 ±一个轮询周期的观察粒度）。

四种模式：
  serial（精准口径）任一时刻只有 1 个管理操作在途 → 服务端队列深度=1，无排队污染
  burst （独立流水并发对照）N 台各自跑完整链路，相位错开 → 墙钟含平台排队
  volley（并发生命周期）    N 个 sandbox 先全部 create 到位，然后每个操作一发令枪：
                          同一瞬间 N 台全 pause、同一瞬间全 resume、同一瞬间全 kill。
                          每个操作的读数 = 该操作在队列深度=N 时的单台耗时分布，
                          这是"n 个快照同时执行生命周期管理"的严格口径。
  load （定速加载）          开环固定 QPS 持续下发到总台数（默认总 100 QPS → 500 台，每秒 +100 台）：
                          总 QPS 均摊到各快照（4 快照 → 每快照 25 QPS），每个快照一个子进程
                          + 独立节拍器等间隔下发 create；每台独立跑 create→echo ok→pause→connect→
                          →echo ok→kill。按秒分档（累计 100/200/…/500 台）记 create→echo ok /
                          pause→connect→echo ok 的 p50/p90/p99，Excel = load_excel.py 产出
                          （定速汇总/分快照/逐台明细/下发节奏/口径说明）。
                          --skip-pause 只测 create→echo ok 一条线（每台 create→echo ok→kill）；kill 被账号级
                          429 拒绝时按指数退避重试（--kill-retry，默认 6 次），不污染 create→echo 读数。
                          父进程中途退出（SSH 断开等）时：--finalize-load <输出前缀> + 原 load 参数，用 4 个子进程
                          分片 .w*.csv/.json 重建合并 CSV / meta / Excel，并补杀泄漏。
  phase （分相串行）        每轮 = 1 个镜像 × 1 个 QPS 档位 × --total 台，四相严格串行（前一相全部完成、
                          间隔 --phase-gap 秒再进下一相）：
                            相 1 create ：开环固定 QPS 下发 create，每台 create→echo ok→挂载探测→应用启动(start_cmd)→应用初始化→业务就绪
                            相 2 pause  ：一次 --batch-size 台、每隔 --batch-interval 秒一批（开环，不等上一批返回）
                            相 3 connect：同相 1 节拍，每台 connect→echo ok→挂载探测→业务就绪（内存快照恢复默认不重新初始化）
                            相 4 kill   ：同相 2 节奏，统计 P50/P90/P99/P100 + 成功率
                          轮次 = --images 顺序 × --qps-list 顺序（2 镜像 × 10/50/100 → 6 轮）；QPS 只作用于
                          create/connect，pause/kill 的批量节奏所有轮相同。逐台打印每阶段的下发/返回墙钟时刻，
                          输出 create→挂载完成 / create→业务就绪（connect 同）的累计分位；100 QPS 轮按 --sla
                          考核 create→挂载 / pause / connect→挂载 的 p90。Excel = phase_excel.py。
                          业务就绪 = 应用就绪：镜像配了 init_cmd（如 POST /internal/v1/runtime/init 启动 Codex）则挂载
                          命中后先同步执行它，再轮询就绪探针（health= / health_cmd=，如 /readyz）首次命中；就绪段耗时
                          含初始化，detail 记 init 耗时与结果（如 init 14.512s 200）。
                          模板不带启动命令时配 start_cmd（+ 存活探针 live=）：脚本在沙箱内后台拉起应用，存活探针首次 200
                          记「应用启动」（单独一段，detail 记 spawn 耗时），之后再走初始化/就绪。

计时口径（全部 perf_counter 单调时钟）：
  - 每个操作：调用发出前最后一个打点 → 返回后第一个打点，窗口内零打印零日志零额外网络调用
  - create_verify / resume_verify / restart_verify：统一"锚点后多久真正可用"口径——
    探针同为 exec `echo ok`，只换锚点：create_verify 锚点=create 返回（拉起后多久真正可用）、
    resume_verify 锚点=resume 返回（恢复后多久真正可用）；读数含失败尝试与 0.1s 重试间隔，
    首条命令成功那一刻即为可用时刻（attempt 次数在 detail）
  - 状态核实（get_info==paused）单列 verify_paused，不混入 pause 耗时

拉起来源：--template 模板直拉，或 --snapshots 快照引用（templateID:buildID，逗号分隔或 @refs.txt，
不足台数自动循环复用）。三种场景：
  1 个快照拉 N 台          python lifecycle_ops_bench.py --snapshots <ref> --count N
  N 个快照同时拉 N 台      python lifecycle_ops_bench.py --snapshots a,b,c --count N --mode volley
  N 个快照并发生命周期     python lifecycle_ops_bench.py --snapshots a,b,c --mode volley --skip-ttl

用法（agentsphere-demo venv）：
  python lifecycle_ops_bench.py                                    # 串行 5 台 + TTL 3台/180s
  python lifecycle_ops_bench.py --count 1 --ttl-count 1 --ttl 90   # 冒烟
  python lifecycle_ops_bench.py --mode volley --count 20 --skip-ttl  # 并发生命周期操作
  python lifecycle_ops_bench.py --mode burst --count 20            # 独立流水并发对照
  python lifecycle_ops_bench.py --skip-ttl                         # 只测管理操作
  python lifecycle_ops_bench.py --snapshots @snapshots.txt --mode load   # 4 快照 100 QPS → 500 台
  python lifecycle_ops_bench.py --snapshots @snapshots.txt --mode load --qps 200 --total 1000
  python lifecycle_ops_bench.py --mode phase --images @images.txt                      # 2 镜像 × 10/50/100 QPS × 4000 台，共 6 轮
  python lifecycle_ops_bench.py --mode phase --images @images.txt --total 30 --qps-list 10 --batch-size 10   # 冒烟
  python lifecycle_ops_bench.py --mode phase --images @images.txt --total 1 --qps-list 10 --batch-size 1     # 单台验证（含 create 时 SFS Turbo 挂载）

输出：屏幕明细 + create 相拉起报告（逐台延迟/分位数/达标率，volley）
     + 每操作分位数统计 + lifecycle_ops_<时间戳>.txt/.csv
     load 另有 .meta.json（分档表/发令器状态）+ 同名 .xlsx（load_excel.py）
     phase 另有 .meta.json（轮次/各相节奏/逐轮汇总）+ 同名 .xlsx（phase_excel.py：汇总/分轮明细/逐台明细/批量节奏/下发节奏/口径说明）
"""
import argparse
import asyncio
import csv
from datetime import datetime
import glob
import json
import math
import os
import re
import shlex
import statistics as st
import sys
import threading
import time

os.environ.setdefault("E2B_API_URL",
                      "https://agentsandbox.cn-southwest-2.myhuaweicloud.com")
os.environ.setdefault("E2B_SANDBOX_URL",
                      "https://default-sandbox-gateway-mq4gcnrxgj.agentgateway"
                      ".cn-southwest-2.huaweicloud-agentnetwork.com")

from e2b import Sandbox, SandboxState  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
TS = time.strftime("%Y%m%d_%H%M%S")

OPS_ORDER = ["create", "create_verify", "pause", "verify_paused", "resume",
             "resume_verify", "restart", "restart_verify", "update_timeout", "kill"]


def percentile(vals, p):
    vals = sorted(vals)
    k = (len(vals) - 1) * p / 100.0
    f = int(k)
    c = min(f + 1, len(vals) - 1)
    return vals[f] if f == c else vals[f] + (vals[c] - vals[f]) * (k - f)


PERCENTILES = [50, 75, 90, 95, 99, 99.9]


def print_lat_stats(data, sla, rep):
    """create 相拉起报告的分位数统计块（与 burst_create 口径一致）。"""
    n = len(data)
    rep.emit(f"\n==================== 时延统计（n={n}，仅成功样本） ====================")
    rep.emit(f"  {'min':<8}{data[0]:.3f}s")
    for p in PERCENTILES:
        rep.emit(f"  {'p' + f'{p:g}':<8}{percentile(data, p):.3f}s")
    rep.emit(f"  {'max':<8}{data[-1]:.3f}s")
    std = st.stdev(data) if n >= 2 else 0.0
    rep.emit(f"  {'mean':<8}{st.mean(data):.3f}s   stddev {std:.3f}s")
    met = sum(1 for x in data if x <= sla)
    rep.emit(f"  达标率(<={sla:g}s): {met}/{n} ({met / n * 100:.1f}%)")


def R(phase, idx, sid, op, elapsed, status="ok", off=0.0, detail=""):
    return {"phase": phase, "idx": idx, "sid": sid, "op": op,
            "elapsed": round(elapsed, 3), "status": status,
            "off": round(off, 3), "detail": detail}


def load_refs(spec, count, fallback):
    """快照引用/模板 → 长度 count 的引用列表（循环复用）。返回 (refs, 去重源数)。"""
    if not spec:
        return [fallback] * count, 1
    if spec.startswith("@"):
        with open(spec[1:], encoding="utf-8") as f:
            ids = [l.strip() for l in f if l.strip() and not l.strip().startswith("#")]
    else:
        ids = [s.strip() for s in spec.split(",") if s.strip()]
    if not ids:
        raise SystemExit("快照引用列表为空")
    return [ids[i % len(ids)] for i in range(count)], len(ids)


class Report:
    def __init__(self, txt_path):
        self.txt_path = txt_path
        self._txt = open(txt_path, "w", encoding="utf-8")
        self.lock = threading.Lock()
        self._stdout_dead = False

    def emit(self, msg=""):
        with self.lock:
            if not self._stdout_dead:
                # stdout 可能是已断开的 SSH 管道（nohup 没重定向时）：写失败只关屏幕输出，不能杀掉长跑
                try:
                    print(msg, flush=True)
                except OSError:
                    self._stdout_dead = True
            self._txt.write(msg + "\n")
            self._txt.flush()

    def close(self):
        self._txt.close()


def echo_timed(sb, label, idx, sid, t0, rows, ready_timeout, anchor=None):
    """echo ok 直到成功。返回 (成功时刻, 计时值)。
    anchor=None：只对成功那次调用计时（兼容口径，不推荐新用）。
    anchor=时刻：成功时刻−anchor，含失败尝试与 0.1s 重试间隔——统一"锚点返回后
    多久真正可用"口径。create_verify 锚点=create 返回，resume_verify 锚点=resume
    返回，restart_verify 锚点=restart 返回；首条命令成功那一刻即为可用时刻。"""
    t_start = time.perf_counter()
    attempt = 0
    while True:
        attempt += 1
        a0 = time.perf_counter()
        try:
            r = sb.commands.run("/bin/sh -c 'echo ok'", user="root", cwd="/root", timeout=15)
            ok = (r.stdout or "").strip() == "ok"
        except Exception:
            ok = False
        a1 = time.perf_counter()
        if ok:
            elapsed = (a1 - anchor) if anchor is not None else (a1 - a0)
            rows.append(R("ops", idx, sid, label, elapsed, "ok", a1 - t0,
                          f"attempt{attempt}"))
            return a1, elapsed
        if time.perf_counter() - t_start > ready_timeout:
            rows.append(R("ops", idx, sid, label, -1, "timeout", a1 - t0,
                          f"{attempt}次尝试未通"))
            return None, None
        time.sleep(0.1)


def run_ops_one(idx, ref, args, rep):
    """单台全流程；逐操作即时打印。返回 rows。"""
    rows = []
    t0 = time.perf_counter()

    def off():
        return time.perf_counter() - t0

    a0 = time.perf_counter()
    try:
        sb = Sandbox.create(template=ref, timeout=args.ops_timeout)
    except Exception as e:
        rows.append(R("ops", idx, "-", "create", -1, f"fail({type(e).__name__})",
                      off(), f"ref={ref}"))
        rep.emit(f"[{idx + 1}] ref={ref} create 失败: {str(e)[:120]}")
        return rows
    a1 = time.perf_counter()
    sid = sb.sandbox_id
    rows.append(R("ops", idx, sid, "create", a1 - a0, "ok", off(), f"ref={ref}"))
    rep.emit(f"[{idx + 1}] {sid[:8]} ref={ref[:28]} create={a1 - a0:.2f}s")

    t_ok, ok_s = echo_timed(sb, "create_verify", idx, sid, t0, rows, args.ready_timeout,
                            anchor=a1)
    if ok_s is not None:
        rep.emit(f"    create_verify={ok_s:.3f}s (create返回→可用; 全程累计 {t_ok - t0:.2f}s)")

    a0 = time.perf_counter()
    sb.pause()
    a1 = time.perf_counter()
    rows.append(R("ops", idx, sid, "pause", a1 - a0, "ok", off()))
    rep.emit(f"    pause={a1 - a0:.2f}s")

    v0 = time.perf_counter()
    try:
        info = sb.get_info()
        state_ok = info.state == SandboxState.PAUSED
        v1 = time.perf_counter()
        rows.append(R("ops", idx, sid, "verify_paused", v1 - v0,
                      "ok" if state_ok else "state_wrong", off(),
                      f"state={info.state}"))
        rep.emit(f"    verify_paused={v1 - v0:.2f}s state={info.state}")
    except Exception as e:
        v1 = time.perf_counter()
        rows.append(R("ops", idx, sid, "verify_paused", v1 - v0,
                      f"fail({type(e).__name__})", off()))
        rep.emit(f"    verify_paused 失败: {str(e)[:80]}")

    c0 = time.perf_counter()
    sb2 = Sandbox.connect(sid)
    c1 = time.perf_counter()
    rows.append(R("ops", idx, sid, "resume", c1 - c0, "ok", off(),
                  "connect(paused)"))
    rep.emit(f"    resume(connect)={c1 - c0:.2f}s")

    _, ok_s = echo_timed(sb2, "resume_verify", idx, sid, t0, rows,
                         args.ready_timeout, anchor=c1)
    if ok_s is not None:
        rep.emit(f"    resume_verify={ok_s:.3f}s")

    fn = getattr(sb2, "restart", None)
    if fn is None:
        rows.append(R("ops", idx, sid, "restart", -1, "unsupported", off(),
                      "SDK/平台无 restart 接口"))
        rep.emit("    restart=UNSUPPORTED（平台未提供）")
    else:
        a0 = time.perf_counter()
        fn()
        a1 = time.perf_counter()
        rows.append(R("ops", idx, sid, "restart", a1 - a0, "ok", off()))
        rep.emit(f"    restart={a1 - a0:.2f}s")
        _, ok_s = echo_timed(sb2, "restart_verify", idx, sid, t0, rows,
                             args.ready_timeout, anchor=a1)
        if ok_s is not None:
            rep.emit(f"    restart_verify={ok_s:.3f}s")

    a0 = time.perf_counter()
    try:
        sb2.set_timeout(args.ops_timeout + 60)
        a1 = time.perf_counter()
        rows.append(R("ops", idx, sid, "update_timeout", a1 - a0, "ok", off(),
                      "TTL+60s"))
        rep.emit(f"    update_timeout={a1 - a0:.2f}s (TTL+60s)")
    except Exception as e:
        rows.append(R("ops", idx, sid, "update_timeout", -1,
                      f"fail({type(e).__name__})", off(), str(e)[:80]))
        rep.emit(f"    update_timeout 失败: {str(e)[:80]}")

    if args.keep:
        rows.append(R("ops", idx, sid, "kill", -1, "skipped(--keep)", off()))
        rep.emit("    kill=skipped(--keep)")
    else:
        k0 = time.perf_counter()
        try:
            sb.kill()
            k1 = time.perf_counter()
            rows.append(R("ops", idx, sid, "kill", k1 - k0, "ok", off()))
            rep.emit(f"    kill={k1 - k0:.2f}s")
        except Exception as e:
            rows.append(R("ops", idx, sid, "kill", -1,
                          f"fail({type(e).__name__})", off()))
            rep.emit(f"    kill 失败: {str(e)[:80]}")
    return rows


def run_volley(args, refs, rep):
    """并发生命周期操作：N 个 sandbox 先全部 create 到位，然后每个操作一发令枪，
    N 台在同一瞬间执行同一个操作（全 pause / 全 resume / 全 kill）。
    每个操作的读数 = 该操作在并发度=N 时的单台耗时分布。返回 rows。"""
    from concurrent.futures import ThreadPoolExecutor

    n = args.count
    rows = []
    lock = threading.Lock()
    recs = [None] * n
    fails = []              # (ref, err)
    times = [None] * n      # 每台 create 的 (send, ret) perf_counter 打点

    def phase(op, label, cur, worker_fn):
        if not cur:
            return
        rep.emit(f"── {label}：{len(cur)} 台并发 ──")
        g = threading.Barrier(len(cur) + 1)

        def guarded(i, rec):
            local = []
            try:
                g.wait(timeout=180)
                worker_fn(i, rec, local)
            except threading.BrokenBarrierError:
                pass
            except Exception as e:
                local.append(R("ops", i, rec["sid"], op, -1,
                               f"fail({type(e).__name__})", 0.0, str(e)[:80]))
            finally:
                with lock:
                    rows.extend(local)

        with ThreadPoolExecutor(max_workers=len(cur)) as pool:
            futs = [pool.submit(guarded, i, rec) for i, rec in cur]
            g.wait(timeout=180)
            t_gun_w = time.time()
            for f in futs:
                f.result()
            t_end_w = time.time()
        ok = sorted(r["elapsed"] for r in rows
                    if r["op"] == op and r["status"] == "ok" and r["elapsed"] >= 0)
        if ok:
            rep.emit(f"{op} 下发时间: {datetime.fromtimestamp(t_gun_w).strftime('%H:%M:%S.%f')[:-3]}"
                     f"  {op} 结束时间: {datetime.fromtimestamp(t_end_w).strftime('%H:%M:%S.%f')[:-3]}")
            ok_rows = [r for r in rows
                       if r["op"] == op and r["status"] == "ok" and r["elapsed"] >= 0]
            for r in sorted(ok_rows, key=lambda r: r["elapsed"]):
                ref = recs[r["idx"]]["ref"] if recs[r["idx"]] else ""
                rep.emit(f"sandbox {r['sid']} [{ref[:24]}] {op} 耗时: {r['elapsed']:.3f}s")
            rep.emit(f"   {op}: n={len(ok)} min={ok[0]:.2f}s "
                     f"p50={percentile(ok, 50):.2f}s max={ok[-1]:.2f}s")

    def living():
        return [(i, r) for i, r in enumerate(recs) if r and not r["dead"]]

    # ── 相 1：create 并发（发令枪统一放行）──
    rep.emit(f"计划拉起 {n} 个沙箱，SLA {args.sla:g}s")
    rep.emit(f"── create：{n} 台并发 ──")
    g = threading.Barrier(n + 1)

    def create_worker(i):
        local = []
        try:
            g.wait(timeout=180)
            a0 = time.perf_counter()
            try:
                sb = Sandbox.create(template=refs[i], timeout=args.ops_timeout)
            except Exception as e:
                local.append(R("ops", i, "-", "create", -1,
                               f"fail({type(e).__name__})", 0.0, f"ref={refs[i]}"))
                with lock:
                    fails.append((refs[i], str(e)))
                return
            a1 = time.perf_counter()
            times[i] = (a0, a1)
            recs[i] = {"sid": sb.sandbox_id, "sb": sb, "sb2": None,
                       "ref": refs[i], "dead": False, "create_ret": a1}
            local.append(R("ops", i, recs[i]["sid"], "create", a1 - a0, "ok",
                           0.0, f"ref={refs[i]}"))
        except threading.BrokenBarrierError:
            pass
        finally:
            with lock:
                rows.extend(local)

    with ThreadPoolExecutor(max_workers=n) as pool:
        futs = [pool.submit(create_worker, i) for i in range(n)]
        g.wait(timeout=180)
        t_gun = time.perf_counter()
        t_gun_wall = time.time()
        for f in futs:
            f.result()

    ok_pairs = [(i, recs[i]) for i in range(n) if recs[i] is not None]
    if ok_pairs:
        wall = max(times[i][1] for i, _ in ok_pairs) - t_gun
        rep.emit(f"\n成功 {len(ok_pairs)}/{n}（成功率 {len(ok_pairs) / n * 100:.1f}%），"
                 f"总墙钟（发令->全部返回）{wall:.3f}s")
        min_send = min(times[i][0] for i, _ in ok_pairs)
        max_ret = max(times[i][1] for i, _ in ok_pairs)
        e2e = max_ret - min_send
        t_send = datetime.fromtimestamp(t_gun_wall + (min_send - t_gun))
        t_done = datetime.fromtimestamp(t_gun_wall + (max_ret - t_gun))
        rep.emit(f"端到端（最早发出 -> 最晚返回）: {e2e:.3f}s，"
                 f"吞吐 {len(ok_pairs) / wall:.2f} 个/s")
        rep.emit(f"create 下发时间: {t_send.strftime('%H:%M:%S.%f')[:-3]}  "
                 f"create 结束时间: {t_done.strftime('%H:%M:%S.%f')[:-3]}")
    else:
        rep.emit(f"\n成功 0/{n}（成功率 0.0%）")
    for ref, err in fails:
        rep.emit(f"创建失败 [{ref[:24]}]: {err[:160]}")
    for i, rec in sorted(ok_pairs, key=lambda p: times[p[0]][1] - times[p[0]][0]):
        rep.emit(f"sandbox {rec['sid']} [{rec['ref'][:24]}] "
                 f"拉起延迟: {times[i][1] - times[i][0]:.3f}s")
    lats = sorted(times[i][1] - times[i][0] for i, _ in ok_pairs)
    if lats:
        print_lat_stats(lats, args.sla, rep)

    def w_create_verify(i, rec, local):
        echo_timed(rec["sb"], "create_verify", i, rec["sid"],
                   time.perf_counter(), local, args.ready_timeout,
                   anchor=rec.get("create_ret"))

    phase("create_verify", "create返回→真正可用(echo)", living(), w_create_verify)

    def w_pause(i, rec, local):
        a0 = time.perf_counter()
        rec["sb"].pause()
        local.append(R("ops", i, rec["sid"], "pause",
                       time.perf_counter() - a0, "ok", 0.0))

    phase("pause", "pause", living(), w_pause)

    def w_verify(i, rec, local):
        v0 = time.perf_counter()
        info = rec["sb"].get_info()
        v1 = time.perf_counter()
        local.append(R("ops", i, rec["sid"], "verify_paused", v1 - v0,
                       "ok" if info.state == SandboxState.PAUSED else "state_wrong",
                       0.0, f"state={info.state}"))

    phase("verify_paused", "状态核实 paused", living(), w_verify)

    def w_resume(i, rec, local):
        c0 = time.perf_counter()
        try:
            rec["sb2"] = Sandbox.connect(rec["sid"])
        except Exception as e:
            rec["dead"] = True
            local.append(R("ops", i, rec["sid"], "resume", -1,
                           f"fail({type(e).__name__})", 0.0, str(e)[:80]))
            return
        ret = time.perf_counter()
        rec["resume_ret"] = ret                    # 锚点：该台 resume 返回时刻
        local.append(R("ops", i, rec["sid"], "resume",
                       ret - c0, "ok", 0.0, "connect(paused)"))

    phase("resume", "resume(connect)", living(), w_resume)

    def w_resume_verify(i, rec, local):
        echo_timed(rec["sb2"], "resume_verify", i, rec["sid"],
                   time.perf_counter(), local, args.ready_timeout,
                   anchor=rec.get("resume_ret"))

    phase("resume_verify", "resume 后命令核实", living(), w_resume_verify)

    def w_restart(i, rec, local):
        fn = getattr(rec["sb2"], "restart", None)
        if fn is None:
            local.append(R("ops", i, rec["sid"], "restart", -1, "unsupported",
                           0.0, "SDK/平台无 restart 接口"))
            return
        a0 = time.perf_counter()
        fn()
        rec["restart_ret"] = time.perf_counter()
        local.append(R("ops", i, rec["sid"], "restart",
                       rec["restart_ret"] - a0, "ok", 0.0))

    phase("restart", "restart", living(), w_restart)

    def w_restart_verify(i, rec, local):
        if getattr(rec["sb2"], "restart", None) is None:
            return
        echo_timed(rec["sb2"], "restart_verify", i, rec["sid"],
                   time.perf_counter(), local, args.ready_timeout,
                   anchor=rec.get("restart_ret"))

    phase("restart_verify", "restart 后命令核实", living(), w_restart_verify)

    def w_update(i, rec, local):
        a0 = time.perf_counter()
        rec["sb2"].set_timeout(args.ops_timeout + 60)
        local.append(R("ops", i, rec["sid"], "update_timeout",
                       time.perf_counter() - a0, "ok", 0.0, "TTL+60s"))

    phase("update_timeout", "update_timeout(TTL+60s)", living(), w_update)

    cur = [(i, r) for i, r in enumerate(recs) if r]
    if args.keep:
        with lock:
            rows.extend(R("ops", i, r["sid"], "kill", -1, "skipped(--keep)", 0.0)
                        for i, r in cur)
        rep.emit("── kill：skipped(--keep) ──")
    else:
        def w_kill(i, rec, local):
            k0 = time.perf_counter()
            try:
                rec["sb"].kill()
            except Exception as e:
                local.append(R("ops", i, rec["sid"], "kill", -1,
                               f"fail({type(e).__name__})", 0.0, str(e)[:80]))
                return
            local.append(R("ops", i, rec["sid"], "kill",
                           time.perf_counter() - k0, "ok", 0.0))

        phase("kill", "kill", cur, w_kill)

    return rows


def run_ttl(args, refs, rep, all_rows):
    rep.emit(f"\n══ TTL 自动销毁观察：{args.ttl_count} 台 / TTL={args.ttl:.0f}s / "
             f"轮询 {args.poll:.1f}s ══")
    recs = []
    for i in range(args.ttl_count):
        t0 = time.perf_counter()
        sb = Sandbox.create(template=refs[i], timeout=args.ttl)
        t_done = time.perf_counter()
        recs.append({"idx": i, "sid": sb.sandbox_id, "sb": sb, "ref": refs[i],
                     "create_s": t_done - t0, "t_done": t_done,
                     "expiry": t_done + args.ttl,
                     "dead": None, "delta": None, "status": "watching"})
        rep.emit(f"  TTL[{i}] {sb.sandbox_id[:8]} ref={refs[i][:28]} "
                 f"create={t_done - t0:.2f}s，{args.ttl:.0f}s 后到期")

    deadline = max(r["expiry"] for r in recs) + args.grace
    fail_streak, first_fail = {}, {}
    while any(r["status"] == "watching" for r in recs):
        now = time.perf_counter()
        if now > deadline:
            break
        for r in recs:
            if r["status"] != "watching" or now < r["expiry"] - 5:
                continue
            try:
                r["sb"].get_info()
                fail_streak[r["sid"]] = 0
            except Exception:
                n = fail_streak.get(r["sid"], 0) + 1
                fail_streak[r["sid"]] = n
                if n == 1:
                    first_fail[r["sid"]] = now
                if n >= 2:
                    r["dead"] = first_fail[r["sid"]]
                    r["delta"] = r["dead"] - r["expiry"]
                    r["status"] = "dead"
                    rep.emit(f"  TTL[{r['idx']}] {r['sid'][:8]} 判死: "
                             f"到期 {r['delta']:+.1f}s")
        time.sleep(args.poll)
    for r in recs:
        if r["status"] == "watching":
            r["status"] = "not_observed"
            rep.emit(f"  TTL[{r['idx']}] {r['sid'][:8]} grace 内未观察到销毁")

    deltas = sorted(r["delta"] for r in recs if r["status"] == "dead")
    rep.emit(f"\n  TTL销毁延迟（计划到期→观察到死亡，n={len(deltas)}，"
             f"未观察到 {sum(1 for r in recs if r['status'] != 'dead')} 台）:")
    if deltas:
        rep.emit(f"    min {deltas[0]:+.1f}s   p50 {percentile(deltas, 50):+.1f}s   "
                 f"max {deltas[-1]:+.1f}s   mean {st.mean(deltas):+.1f}s")
    for r in recs:
        all_rows.append(R("ttl", r["idx"], r["sid"], "ttl_destroy",
                          r["delta"] if r["delta"] is not None else -1,
                          r["status"], 0.0,
                          f"create={r['create_s']:.2f}s ref={r['ref']}"))


# ── load（定速加载）模式 ─────────────────────────────────────────
LOAD_COLS = ["phase", "idx", "wid", "seq", "sid", "op", "elapsed", "status", "off",
             "detail", "level", "qps", "ref", "snap", "sched_ts", "issue_ts", "late_ms"]


def build_load_levels(args, n_ref):
    """定速加载按 --bucket-seconds 切成等时的若干档（level），每档单独统计。
    → [{"level", "qps", "per"[每快照 QPS], "dur", "offset", "n"[每快照台数], "cum"[累计台数]}]
    每快照 QPS = 总 QPS ÷ 快照数、每快照台数 = 总台数 ÷ 快照数（不整除时前几个各 +1）；
    每快照第 i 台的计划时刻 = i ÷ 每快照 QPS，按计划时刻落档，所以末档可能不满。"""
    qb, qe = divmod(args.qps, n_ref)
    per = [qb + (1 if i < qe else 0) for i in range(n_ref)]
    tb, te = divmod(args.total, n_ref)
    tot = [tb + (1 if i < te else 0) for i in range(n_ref)]
    b = args.bucket_seconds
    dur = max((tot[w] / per[w] for w in range(n_ref)), default=0.0)
    n_lv = max(1, int(math.ceil(dur / b - 1e-9)))
    levels, cum = [], 0
    for k in range(n_lv):
        n = []
        for w in range(n_ref):
            lo = min(int(math.ceil(k * b * per[w] - 1e-9)), tot[w])
            hi = min(int(math.ceil((k + 1) * b * per[w] - 1e-9)), tot[w])
            n.append(max(0, hi - lo))
        cum += sum(n)
        levels.append({"level": k + 1, "qps": args.qps, "per": per, "dur": b,
                       "offset": round(k * b, 6), "n": n, "cum": cum})
    return levels


async def _echo_ok(sb, o):
    """echo ok 直到成功。返回 (成功时刻, 尝试次数, 最后错误)；超时返回 (None, 次数, 错误)。
    与 echo_timed 同口径：探针 exec echo ok，失败 0.1s 后重试，首条成功那一刻 = 可用时刻。"""
    t_start = time.perf_counter()
    att, err = 0, ""
    while True:
        att += 1
        try:
            r = await sb.commands.run(o["echo_cmd"], user="root", cwd="/root",
                                      timeout=o["echo_timeout"])
            if (r.stdout or "").strip() == "ok":
                return time.perf_counter(), att, ""
            err = f"stdout={(r.stdout or '')[:40]!r}"
        except Exception as e:
            err = f"{type(e).__name__}: {str(e)[:80]}"
        if time.perf_counter() - t_start > o["ready_timeout"]:
            return None, att, err
        await asyncio.sleep(0.1)


async def _lag_monitor(loop, stop, out, interval=0.02):
    """事件循环延迟采样：sleep(interval) 实际超出的量，用来判断发令器是否饱和。"""
    while not stop.is_set():
        t = loop.time()
        await asyncio.sleep(interval)
        d = loop.time() - t - interval
        if d > 0:
            out.append(d)


def _lag_stats(lag):
    if not lag:
        return {"p50": 0.0, "p99": 0.0, "max": 0.0}
    s = sorted(lag)
    return {"p50": round(percentile(s, 50) * 1000, 1),
            "p99": round(percentile(s, 99) * 1000, 1),
            "max": round(s[-1] * 1000, 1)}


async def _kill_retry(kill_fn, attempts, gap0, wlog=None, tag=""):
    """调 kill_fn() 直到成功或用完次数：平台对 pause/kill 有账号级 429 限流（100 QPS 下累计
    约 1200 台后 kill 会被拒），失败间隔 gap0×2 指数退避（上限 8s）等配额恢复。
    → (found | None, 实际尝试次数, 最后一次异常 | None)；attempts=1 即单次调用不重试。"""
    gap, exc = gap0, None
    for i in range(1, max(1, attempts) + 1):
        try:
            return (await kill_fn()), i, None
        except Exception as e:
            exc = e
            if i < attempts:
                if wlog:
                    wlog(f"{tag} kill 第 {i} 次失败，{gap:g}s 后重试: {type(e).__name__}: {str(e)[:80]}")
                await asyncio.sleep(gap)
                gap = min(gap * 2, 8.0)
    return None, max(1, attempts), exc


async def _load_worker(wid, ref, levels, t0_epoch, csv_path, json_path, log_path, o):
    """子进程主体：一个快照一个事件循环一个节拍器，开环等间隔下发，每台独立跑完整链路。
    不论上一台是否完成都按节拍下发（开环）；每台末尾必 kill，异常中断的台交给收尾清扫。"""
    from e2b import AsyncSandbox
    loop = asyncio.get_running_loop()
    loop_t0 = loop.time() + (t0_epoch - time.time())
    w0 = time.perf_counter()
    snap = ref.split(":", 1)[1] if ":" in ref else ""
    log = open(log_path, "w", encoding="utf-8")

    def wlog(msg):
        log.write(f"[{time.strftime('%H:%M:%S')}] {msg}\n")
        log.flush()

    lag, stop = [], asyncio.Event()
    mon = loop.create_task(_lag_monitor(loop, stop, lag))
    fh = open(csv_path, "w", newline="", encoding="utf-8-sig")
    wr = csv.DictWriter(fh, fieldnames=LOAD_COLS, extrasaction="ignore")
    wr.writeheader()
    stt = {"rows": 0, "done": 0, "kill_fail": [], "kill_retried": 0}

    def emit_row(r):
        wr.writerow(r)
        fh.flush()                       # 逐行落盘，父进程靠分片 CSV 做心跳进度
        stt["rows"] += 1

    async def kill(sb, sid, row):
        """流程末尾销毁，被拒按指数退避重试（等待计入 kill 耗时，detail 记 attempt 次数）。"""
        k0 = time.perf_counter()
        found, att_k, exc = await _kill_retry(sb.kill, o["kill_retry"] + 1, o["kill_retry_gap"],
                                              wlog, f"flow {sid[:8]}")
        if exc is None:
            stt["kill_retried"] += att_k > 1
            row(sid, "kill", time.perf_counter() - k0, "ok",
                (f"attempt{att_k} " if att_k > 1 else "") + ("" if found else "not_found"))
        else:
            row(sid, "kill", None, f"fail({type(exc).__name__})", str(exc)[:80])
            stt["kill_fail"].append(sid)

    async def flow(seq, L, sched_epoch, issue_epoch, late_ms):
        c0 = time.perf_counter()
        sid = "-"
        base = {"phase": "load", "idx": wid * 1000000 + seq, "wid": wid, "seq": seq,
                "level": L["level"], "qps": L["qps"], "ref": ref, "snap": snap,
                "sched_ts": f"{sched_epoch:.3f}", "issue_ts": f"{issue_epoch:.3f}",
                "late_ms": round(late_ms, 1)}

        def row(sid_, op, elapsed, status, detail=""):
            r = dict(base)
            r.update(sid=sid_, op=op, status=status, detail=detail,
                     elapsed=round(elapsed, 3) if elapsed is not None else -1,
                     off=round(time.perf_counter() - c0, 3))
            emit_row(r)

        try:
            try:
                sb = await AsyncSandbox.create(template=ref, timeout=o["timeout"])
            except Exception as e:
                row("-", "create", None, f"fail({type(e).__name__})",
                    f"ref={ref} err={str(e)[:120]}")
                return
            c1 = time.perf_counter()
            sid = sb.sandbox_id
            row(sid, "create", c1 - c0, "ok", f"ref={ref}")
            t_ok, att, err = await _echo_ok(sb, o)
            if t_ok is None:
                row(sid, "create_verify", None, "timeout", f"{att}次尝试未通 {err}")
                await kill(sb, sid, row)
                return
            row(sid, "create_verify", t_ok - c1, "ok", f"attempt{att}")
            if o["skip_pause"]:             # 只测 create→echo ok 一条线：直接销毁
                await kill(sb, sid, row)
                return
            p0 = time.perf_counter()
            att_p = 0
            while True:
                att_p += 1
                try:
                    await sb.pause()
                    p1 = time.perf_counter()
                    row(sid, "pause", p1 - p0, "ok", f"attempt{att_p}" if att_p > 1 else "")
                    break
                except Exception as e:
                    if att_p > o["pause_retry"]:
                        row(sid, "pause", None, f"fail({type(e).__name__})", exc_detail(e))
                        await kill(sb, sid, row)
                        return
                    wlog(f"flow {seq} pause 第 {att_p} 次失败，{o['pause_retry_gap']}s 后重试: "
                         f"{type(e).__name__}: {str(e)[:80]}")
                    await asyncio.sleep(o["pause_retry_gap"])
            try:
                sb2 = await AsyncSandbox.connect(sid)
                c2 = time.perf_counter()
                row(sid, "resume", c2 - p1, "ok", "connect(paused)")
            except Exception as e:
                row(sid, "resume", None, f"fail({type(e).__name__})", exc_detail(e))
                await kill(sb, sid, row)
                return
            t_ok2, att2, err2 = await _echo_ok(sb2, o)
            if t_ok2 is None:
                row(sid, "resume_verify", None, "timeout", f"{att2}次尝试未通 {err2}")
            else:
                row(sid, "resume_verify", t_ok2 - c2, "ok", f"attempt{att2}")
            await kill(sb, sid, row)
        except Exception as e:
            wlog(f"flow {seq} 未预期异常: {type(e).__name__}: {str(e)[:120]}")
            if sid != "-":
                stt["kill_fail"].append(sid)          # 交给收尾清扫
        finally:
            stt["done"] += 1

    seq, pending = 0, []
    wlog(f"worker {wid} 快照 {snap[:8]} 就绪，距 T0 {loop_t0 - loop.time():.1f}s")
    for L in levels:
        rate, n = L["per"][wid], L["n"][wid]
        if n <= 0 or rate <= 0:
            continue
        late_max = 0.0
        for i in range(n):
            target = loop_t0 + L["offset"] + i / rate
            d = target - loop.time()
            if d > 0:
                await asyncio.sleep(d)
            now = loop.time()
            late = now - target
            late_max = max(late_max, late)
            pending.append(loop.create_task(
                flow(seq, L, t0_epoch + L["offset"] + i / rate, t0_epoch + (now - loop_t0), late)))
            seq += 1
        wlog(f"第 {L['level']} 档（累计 {L['cum']} 台；总 {L['qps']} QPS，本快照 {rate} QPS）下发 {n} 台，"
             f"t+{loop.time() - loop_t0:.2f}s，本档发令延迟 max {late_max * 1000:.1f}ms")
    wlog(f"全部下发完成（{seq} 台），等待在途流程…")
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
    stop.set()
    await mon
    wlog(f"在途流程全部结束 t+{loop.time() - loop_t0:.2f}s，收尾清扫 {len(stt['kill_fail'])} 台")
    leaked = []
    for sid in stt["kill_fail"]:
        # 收尾清扫：限流退去需要几十秒，7 次 × 指数退避（2→8s）最多再等约 40s
        found, att_k, exc = await _kill_retry(lambda s=sid: AsyncSandbox.kill(s), 7, 2.0,
                                              wlog, f"清扫 {sid[:8]}")
        if found is None:
            leaked.append(sid)
    fh.flush()
    fh.close()
    summary = {"wid": wid, "ref": ref, "snap": snap, "issued": seq, "done": stt["done"],
               "rows": stt["rows"], "kill_fail": stt["kill_fail"], "kill_retried": stt["kill_retried"],
               "leaked": leaked, "lag_ms": _lag_stats(lag), "wall_s": round(time.perf_counter() - w0, 1)}
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    wlog(f"worker {wid} 结束：下发 {seq}，行 {stt['rows']}，事件循环延迟 p99 "
         f"{summary['lag_ms']['p99']}ms，kill 重试成功 {stt['kill_retried']} 台，泄漏 {len(leaked)}")
    log.close()


def load_worker_main(wid, ref, levels, t0_epoch, csv_path, json_path, log_path, o):
    """子进程入口（multiprocessing spawn）：独立解释器 → 独立事件循环 + 独立连接池。"""
    asyncio.run(_load_worker(wid, ref, levels, t0_epoch, csv_path, json_path, log_path, o))


def _part_progress(paths):
    """子进程分片 CSV 的进度：(已下发, 已完成)。"""
    issued = done = 0
    for p in paths:
        try:
            with open(p, encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    op = r.get("op")
                    if op == "create":
                        issued += 1
                        if r.get("status") != "ok":
                            done += 1
                    elif op == "kill":
                        done += 1
        except (OSError, UnicodeDecodeError, csv.Error):
            pass                       # 文件还在写 / 刚建好，下一轮再看
    return issued, done


def run_load(args, refs, rep, csv_path):
    """定速加载主控：每个快照一个子进程，各自开环节拍器按固定 QPS 等间隔下发到总台数；
    父进程只负责对齐 T0、心跳、合并分片 CSV、清扫泄漏、汇总与 Excel。返回合并后的 rows。"""
    import multiprocessing as mp
    uniq = list(dict.fromkeys(refs))
    n_ref = len(uniq)
    if args.qps < n_ref or args.total < n_ref:
        raise SystemExit(f"--qps/--total 不能小于快照数 {n_ref}（每个快照至少 1 QPS / 1 台）")
    levels = build_load_levels(args, n_ref)
    total = sum(sum(L["n"]) for L in levels)
    duration = levels[-1]["offset"] + levels[-1]["dur"]
    logs_dir = os.path.join(BASE, "logs")
    os.makedirs(logs_dir, exist_ok=True)
    stem = csv_path[:-4]

    chain = ("create→echo ok→kill" if args.skip_pause
             else "create→echo ok→pause→connect→echo ok→kill")
    rep.emit(f"\n[{time.strftime('%H:%M:%S')}] === 定速加载：{n_ref} 个快照 × 独立子进程，"
             f"开环固定 {args.qps} QPS → {total} 台"
             + ("（只测 create→echo ok 一条线）" if args.skip_pause else "") + " ===")
    rep.emit(f"{'档':<4}{'累计台数':>9}{'总QPS':>7}{'每快照QPS':>16}{'时长':>7}{'台数':>6}  起止")
    for L in levels:
        per = "/".join(str(x) for x in L["per"])
        rep.emit(f"{L['level']:<4}{L['cum']:>9}{L['qps']:>7}{per:>16}{L['dur']:>6.1f}s{sum(L['n']):>6}  "
                 f"t+{L['offset']:.1f}s ~ t+{L['offset'] + L['dur']:.1f}s")
    rep.emit(f"合计 {total} 台，加载时长 {duration:.1f}s；单台链路（{chain}）约 "
             f"{'1~2s' if args.skip_pause else '2~6s'}，"
             f"在途台数 ≈ {args.qps} QPS × 单台耗时，峰值约 {int(args.qps * (2 if args.skip_pause else 5))} 台量级")
    rep.emit("快照: " + " | ".join(
        f"w{i}={(r.split(':', 1)[1] if ':' in r else r)[:8]}" for i, r in enumerate(uniq)))

    t0_epoch = time.time() + 5.0
    o = {"timeout": args.ops_timeout, "ready_timeout": args.ready_timeout,
         "echo_cmd": "echo ok", "echo_timeout": 15,
         "pause_retry": args.pause_retry, "pause_retry_gap": 0.5,
         "skip_pause": args.skip_pause,
         "kill_retry": args.kill_retry, "kill_retry_gap": 0.5}
    ctx = mp.get_context("spawn")
    procs = []
    for wid, ref in enumerate(uniq):
        pp = ctx.Process(target=load_worker_main,
                         args=(wid, ref, levels, t0_epoch, f"{stem}.w{wid}.csv",
                               f"{stem}.w{wid}.json",
                               os.path.join(logs_dir, f"load_{TS}_w{wid}.log"), o))
        pp.start()
        procs.append(pp)
    rep.emit(f"T0 = {datetime.fromtimestamp(t0_epoch).strftime('%H:%M:%S.%f')[:-3]}"
             f"（{n_ref} 个子进程已启动）")
    parts = [f"{stem}.w{i}.csv" for i in range(len(procs))]
    last = 0.0
    while any(p.is_alive() for p in procs):
        time.sleep(1.0)
        now = time.time()
        if now >= t0_epoch and now - last >= 5.0:
            last = now
            issued, done = _part_progress(parts)
            rep.emit(f"[t+{now - t0_epoch:5.1f}s] 已下发 {issued}/{total}，在途 {issued - done}，已完成 {done}")
    for p in procs:
        p.join()
    bad = [f"w{i}(exit {p.exitcode})" for i, p in enumerate(procs) if p.exitcode not in (0, None)]
    if bad:
        rep.emit(f"⚠ 子进程异常退出: {', '.join(bad)}（详见 logs/load_{TS}_w*.log）")

    rows = []
    for pth in parts:
        if os.path.exists(pth):
            with open(pth, encoding="utf-8-sig") as f:
                rows.extend(csv.DictReader(f))
    _load_post(args, stem, csv_path, rows, uniq, levels, total, duration, t0_epoch, rep,
               run_at=time.strftime("%Y-%m-%d %H:%M:%S"), cmd=" ".join(sys.argv))
    return rows


def _load_post(args, stem, csv_path, rows, uniq, levels, total, duration, t0_epoch, rep,
               run_at=None, cmd=None):
    """子进程分片合并后的收尾（run_load 与 --finalize-load 共用）：合并 CSV 落盘 → 子进程状态 →
    父进程补杀泄漏 → meta.json → 控制台汇总行。返回 meta_path。"""
    rows.sort(key=lambda r: (float(r["issue_ts"]), int(r["wid"]), int(r["seq"])))
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=LOAD_COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    rep.emit(f"\n合并 {len(rows)} 行 → {csv_path}")

    sums = []
    for pth in sorted(glob.glob(f"{stem}.w*.json"),
                      key=lambda p: int(re.search(r"\.w(\d+)\.json$", p).group(1))):
        with open(pth, encoding="utf-8") as f:
            sums.append(json.load(f))
    lag_p99 = max((s["lag_ms"]["p99"] for s in sums), default=0.0)
    lag_max = max((s["lag_ms"]["max"] for s in sums), default=0.0)
    rep.emit(f"发令器事件循环延迟：p99 最大 {lag_p99}ms / max {lag_max}ms"
             + ("  ⚠ 发令器可能饱和，读数含客户端排队" if lag_p99 > 50 else "  （未饱和）"))
    leaked = [sid for s in sums for sid in s["leaked"]]
    n_retried = sum(s.get("kill_retried", 0) for s in sums)
    if n_retried:
        rep.emit(f"kill 首次被拒、流程内重试后成功的台数：{n_retried}（重试等待计入 kill 耗时，不影响 create→echo 读数）")
    if leaked:
        rep.emit(f"⚠ 子进程清扫后仍有 {len(leaked)} 台未 kill，父进程再试（3 次 × 退避 5/15s，8 线程）…")
        import concurrent.futures as cf
        rest = []
        lock = threading.Lock()

        def _parent_kill(sid):
            for i in range(3):
                try:
                    Sandbox.kill(sid)            # 返回 False = 已不存在，同样算清掉
                    return
                except Exception as e:
                    if i == 2:
                        with lock:
                            rest.append(sid)
                            rep.emit(f"  kill {sid[:8]} 失败: {str(e)[:80]}")
                    else:
                        time.sleep(5 * (i + 1))
        with cf.ThreadPoolExecutor(max_workers=8) as ex:
            list(ex.map(_parent_kill, leaked))
        leaked = rest
    if leaked:
        rep.emit(f"⚠ 泄漏 {len(leaked)} 台（TTL {args.ops_timeout}s 后平台自动销毁）: "
                 + ", ".join(s[:8] for s in leaked))

    meta = {"run_at": run_at or time.strftime("%Y-%m-%d %H:%M:%S"), "t0_epoch": t0_epoch,
            "cmd": cmd or " ".join(sys.argv), "refs": uniq, "levels": levels, "total": total,
            "duration": duration,
            "params": {"qps": args.qps, "total": args.total, "bucket_seconds": args.bucket_seconds,
                       "pause_retry": args.pause_retry, "skip_pause": args.skip_pause,
                       "kill_retry": args.kill_retry,
                       "ops_timeout": args.ops_timeout, "ready_timeout": args.ready_timeout,
                       "sla": args.sla},
            "workers": sums, "leaked": leaked}
    meta_path = stem + ".meta.json"
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)

    try:
        import load_excel
        for ln in load_excel.summary_lines(csv_path, meta_path):
            rep.emit(ln)
    except Exception as e:
        rep.emit(f"汇总失败: {type(e).__name__}: {str(e)[:120]}")
    rep.emit(f" META -> {meta_path}")
    return meta_path


def finalize_load(args, stem, rep):
    """父进程中途退出（典型：nohup 没把 stdout 重定向进文件，SSH 断开 → 管道破裂）后，用 4 个子进程
    分片 <stem>.w*.csv / .w*.json 重建合并 CSV / meta / 汇总行（父进程补杀泄漏也照做）。
    其余 load 参数（--snapshots --qps --total --bucket-seconds --skip-pause …）按原命令传。
    T0 取首台的 sched_ts（= T0 + 0，精度 ±0.5ms）。返回 (csv_path, meta_path)。"""
    _, n_src = load_refs(args.snapshots, 1, args.template)
    uniq = list(dict.fromkeys(load_refs(args.snapshots, n_src, args.template)[0]))
    levels = build_load_levels(args, len(uniq))
    total = sum(sum(L["n"]) for L in levels)
    duration = levels[-1]["offset"] + levels[-1]["dur"]
    parts = sorted(glob.glob(f"{stem}.w*.csv"),
                   key=lambda p: int(re.search(r"\.w(\d+)\.csv$", p).group(1)))
    if not parts:
        raise SystemExit(f"没找到分片 {stem}.w*.csv")
    rows = []
    for pth in parts:
        with open(pth, encoding="utf-8-sig") as f:
            rows.extend(csv.DictReader(f))
    if not rows:
        raise SystemExit(f"分片 {stem}.w*.csv 为空")
    t0_epoch = min(float(r["sched_ts"]) for r in rows)
    mm = re.search(r"_(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})_load", os.path.basename(stem))
    run_at = (f"{mm.group(1)}-{mm.group(2)}-{mm.group(3)} {mm.group(4)}:{mm.group(5)}:{mm.group(6)}"
              if mm else time.strftime("%Y-%m-%d %H:%M:%S"))
    rep.emit(f"\n[{time.strftime('%H:%M:%S')}] === 由 {len(parts)} 个分片重建定速加载汇总（T0 ≈ "
             f"{datetime.fromtimestamp(t0_epoch).strftime('%H:%M:%S.%f')[:-3]}）===")
    csv_path = stem + ".csv"
    meta_path = _load_post(args, stem, csv_path, rows, uniq, levels, total, duration, t0_epoch, rep,
                           run_at=run_at, cmd=" ".join(sys.argv))
    return csv_path, meta_path


# ── phase（分相串行：create → pause → connect → kill，镜像 × QPS 多轮）────────────
#
# 测试模型：每轮 = 1 个镜像 × 1 个 QPS 档位 × --total 台，四相严格串行（前一相全部完成、间隔 --phase-gap 秒）：
#   相 1 create ：开环固定 QPS 下发 create，每台 create→echo ok→挂载探测→应用启动(start_cmd)→应用初始化→业务就绪（探针链）
#   相 2 pause  ：一次 --batch-size 台、每隔 --batch-interval 秒一批（开环，不等上一批返回），直到全部下发完
#   相 3 connect：同相 1 节拍，每台 connect→echo ok→挂载探测→业务就绪（内存快照恢复默认不重新初始化）
#   相 4 kill   ：同相 2 节奏，统计 P50/P90/P99/P100 + 成功率
# 轮次 = --images 顺序 × --qps-list 顺序（2 镜像 × 10/50/100 → 6 轮）；QPS 只作用于 create/connect，
# pause/kill 的批量节奏所有轮相同。逐台打印每阶段的下发/返回墙钟时刻，累计口径 create→挂载完成 /
# create→业务就绪（connect 同），100 QPS 轮按 --sla 考核 create→挂载 / pause / connect→挂载 的 p90。
# 业务就绪 = 应用就绪：镜像配了 init_cmd（如 POST /internal/v1/runtime/init 启动 Codex）则挂载命中后先同步执行它，
# 再轮询就绪探针（health= / health_cmd=，如 /readyz）首次命中；就绪段耗时含初始化，detail 记 init 耗时与结果。
# connect 链默认不重新初始化（keep_memory 内存快照恢复后应用状态仍在）；--pause-drop-memory 冷启动 / --init-on-resume 才重跑。
PHASE_COLS = ["round", "image", "ref", "qps", "idx", "sid", "op", "issue_ts", "ret_ts",
              "elapsed", "status", "detail", "sched_ts", "late_ms", "batch"]
PHASE_ASSESS_QPS = 100      # 考核轮：该 QPS 档的 create→挂载 / pause / connect→挂载 p90 对照 --sla
CHAIN_CREATE = ("create", "echo", "mount", "start", "ready")
CHAIN_CONNECT = ("connect", "resume_echo", "resume_mount", "resume_start", "resume_ready")
STAGE_LABEL = {"create": "create", "echo": "echo ok", "mount": "挂载", "start": "启动", "ready": "就绪",
               "connect": "connect", "resume_echo": "echo ok", "resume_mount": "挂载", "resume_start": "启动",
               "resume_ready": "就绪", "pause": "pause", "kill": "kill"}
MOUNTINFO_CMD = "cat /proc/self/mountinfo"
START_SCRIPT = "/tmp/.lifecycle_start.sh"        # start_cmd 写进脚本再 setsid nohup 后台拉起（stdout/stderr 重定向，envd 不会等它）
START_LOG = "/tmp/.lifecycle_start.log"
_MOUNT_ESC = (("\\040", " "), ("\\011", "\t"), ("\\012", "\n"), ("\\134", "\\"))
STORAGE_KEY_DEFAULT = "agentsandbox.storage.sfs"   # 沙箱级 SFS Turbo 挂载的 metadata key（平台实测：其它键名被当普通 metadata 忽略，此键会校验 storageConfig.sfsTurboMounts）
STORAGE_MOUNT_PREFIXES = ("/home/", "/mnt/", "/data/", "/tmp/")   # 平台限制：mountDir 必须在这些目录下（/aio、/data0/x 都被 400 拒绝）


def hms(ts):
    """墙钟时刻 HH:MM:SS.mmm（phase 逐台各阶段的下发/返回时刻用它打印）。"""
    return time.strftime("%H:%M:%S", time.localtime(ts)) + f".{int((ts % 1) * 1000):03d}"


def mountinfo_hit(text, mount_point):
    """/proc/self/mountinfo 里是否已有「挂载点 == mount_point 且挂载选项 rw（非 ro）」的条目。
    行格式：mountID parentID major:minor root 挂载点 挂载选项 [共享传播等可选字段…] - fstype 源 超级块选项；
    挂载点中的空格/制表/换行/反斜杠以 \040 \011 \012 \134 转义，比较前还原。"""
    want = mount_point.rstrip("/") or "/"
    for ln in (text or "").splitlines():
        parts = ln.split()
        if len(parts) < 7:
            continue
        mp = parts[4]
        for esc, ch in _MOUNT_ESC:
            mp = mp.replace(esc, ch)
        if (mp.rstrip("/") or "/") != want:
            continue
        opts = parts[5].split(",")
        if "rw" in opts and "ro" not in opts:
            return True
    return False


def _file_value(v):
    """`@path` → 文件里首个非空、非 # 注释行（去首尾空白）；其它值原样返回。
    给 --sfs-id / images.txt 的 sfs_id= 用：把 SFS Turbo 文件系统 UUID 单独存在一个文件里，脚本直接引用，不抄进命令行。"""
    if not v or not v.startswith("@"):
        return v
    path = v[1:]
    try:
        with open(path, encoding="utf-8") as f:
            for ln in f:
                s = ln.strip()
                if s and not s.startswith("#"):
                    return s
    except OSError as e:
        raise SystemExit(f"读取 {path!r} 失败（sfs_id=@文件）：{e}")
    raise SystemExit(f"{path!r} 里没有可用内容（需要一行 SFS Turbo 文件系统 UUID）")


def parse_images(spec, fallback, dflt_mount, dflt_health, dflt_health_cmd, dflt_sfs=None, dflt_storage_key="",
                 dflt_init_cmd="", dflt_start_cmd="", dflt_live=""):
    """--images → [{ref, name, mount, health, health_cmd, init_cmd, start_cmd, live, sfs, storage_json, storage_key}]，
    顺序即轮次顺序。逗号列表：只给引用（templateID 或 templateID:snapshotID），标签取模板段前 8 位，挂载点/就绪探针/
    初始化/启动命令/存活探针/存储挂载取全局默认；
    @file：每行 `ref [name=标签] [mount=挂载点] [health=URL] [health_cmd="shell 命令"] [init_cmd="shell 命令"]
                 [start_cmd="shell 启动命令"] [live=存活探针URL] [sfs_id=文件系统UUID 或 @存着UUID的文件]
                 [sfs_root=共享根] [sfs_path=共享路径] [sfs_ro=1] [sfs_cred=1] [storage_json='{...}'] [storage_key=metadata键]`
    （shlex 切分，# 注释；带空格的值用 "…" 包住，值内的双引号写成 \\"），
    每个镜像可单独配挂载点、就绪探针、应用初始化/启动命令与 create 时注入的 SFS Turbo 挂载（见 storage_metadata）。
    start_cmd：模板不带启动命令时，由脚本在沙箱内后台拉起应用（如 uvicorn），存活探针 live= 首次 200 记「应用启动」；
    init_cmd：业务就绪 = 应用就绪——挂载命中后先同步执行它（如 POST /internal/v1/runtime/init 启动 Codex），再轮询就绪探针。"""
    def flag(v):
        return str(v).strip().lower() in ("1", "true", "yes", "on")

    dflt_sfs = dict(dflt_sfs or {})
    dflt_sfs["id"] = _file_value(dflt_sfs.get("id", ""))

    def one(ref, kv):
        return {"ref": ref, "name": kv.get("name") or ref.split(":", 1)[0][:8],
                "mount": kv.get("mount") or dflt_mount,
                "health": kv.get("health") or dflt_health,
                "health_cmd": kv.get("health_cmd") or dflt_health_cmd,
                "init_cmd": kv.get("init_cmd") or dflt_init_cmd,
                "start_cmd": kv.get("start_cmd") or dflt_start_cmd,
                "live": kv.get("live") or dflt_live,
                "sfs": {"id": _file_value(kv.get("sfs_id")) or dflt_sfs.get("id", ""),
                        "root": kv.get("sfs_root") or dflt_sfs.get("root", "/"),
                        "path": kv.get("sfs_path") or dflt_sfs.get("path", ""),
                        "ro": flag(kv["sfs_ro"]) if "sfs_ro" in kv else bool(dflt_sfs.get("ro")),
                        "cred": flag(kv["sfs_cred"]) if "sfs_cred" in kv else bool(dflt_sfs.get("cred"))},
                "storage_json": kv.get("storage_json", ""),
                "storage_key": kv.get("storage_key") or dflt_storage_key}

    if not spec:
        return [one(fallback, {})]
    if spec.startswith("@"):
        with open(spec[1:], encoding="utf-8") as f:
            lines = [l.strip() for l in f if l.strip() and not l.strip().startswith("#")]
    else:
        lines = [s.strip() for s in spec.split(",") if s.strip()]
    if not lines:
        raise SystemExit("--images 列表为空")
    out = []
    for ln in lines:
        try:
            toks = shlex.split(ln, posix=True)
        except ValueError as e:
            raise SystemExit(f"--images 行解析失败（引号不成对？）: {ln[:60]!r}: {e}")
        kv = {}
        for t in toks[1:]:
            k, _, v = t.partition("=")
            if k in ("name", "mount", "health", "health_cmd", "init_cmd", "start_cmd", "live", "sfs_id", "sfs_root",
                     "sfs_path", "sfs_ro", "sfs_cred", "storage_json", "storage_key"):
                kv[k] = v
        out.append(one(toks[0], kv))
    return out


def storage_metadata(img):
    """镜像在 create 时注入的沙箱级持久化存储挂载 → (metadata dict 或 None, 人读描述)。
    官方 SDK 文档「存储管理」：沙箱级挂载走 Sandbox.create(metadata=...)，OBS 为
    metadata["agentsandbox.storage.obs"] = json.dumps({"obsMounts": [...]}); SFS Turbo 同构，键名
    agentsandbox.storage.sfs（2026-11-28 对平台实测确认：其它键名被当普通 metadata 原样存回、不生效）：
    metadata["agentsandbox.storage.sfs"] = json.dumps({"sfsTurboMounts": [挂载项]}, separators=(",", ":"))，
    挂载项字段与 Template.build storage_config.sfsTurboMounts 一致：sfsTurboId（文件系统 UUID）/ shareRoot（须以 /
    开头）/ sharePath（可省）/ mountDir / readOnly / withSessionCredential，mountDir = 该镜像的挂载点。
    平台硬限制（实测 400）：mountDir 必须位于 /home /mnt /data /tmp 之下（/aio、/data0/x 均被拒）。
    前提：模板出站网络为 VPC 模式（networkMode=private）。镜像给了 storage_json= 则原样作为该 key 的值。"""
    key = img.get("storage_key") or STORAGE_KEY_DEFAULT
    raw = img.get("storage_json") or ""
    if raw:
        try:
            json.loads(raw)
        except ValueError as e:
            raise SystemExit(f"镜像 {img['name']} 的 storage_json 不是合法 JSON: {e}")
        return {key: raw}, f"{key}={raw}"
    s = img.get("sfs") or {}
    if not s.get("id"):
        return None, ""
    if not img.get("mount"):
        raise SystemExit(f"镜像 {img['name']} 配了 SFS Turbo（sfs_id={s['id']}）但没有挂载点："
                         "mountDir 与挂载探测都需要它（images.txt mount= 或 --mount-point）")
    if not img["mount"].startswith(STORAGE_MOUNT_PREFIXES):
        raise SystemExit(f"镜像 {img['name']} 的挂载点 {img['mount']} 不能作 SFS Turbo 的 mountDir：平台只允许 "
                         f"{' '.join(p.rstrip('/') for p in STORAGE_MOUNT_PREFIXES)} 之下的路径"
                         "（如 /mnt/aio；业务写死 /aio 的话在镜像里做个软链）")
    if s.get("path") and not str(s["path"]).startswith("/"):
        raise SystemExit(f"镜像 {img['name']} 的 sfs_path={s['path']} 须以 / 开头（sharePath）")
    m = {"sfsTurboId": s["id"], "shareRoot": s.get("root") or "/", "sharePath": s.get("path") or "",
         "mountDir": img["mount"], "readOnly": bool(s.get("ro")), "withSessionCredential": bool(s.get("cred"))}
    share = ((s.get("root") or "/").rstrip("/") + "/" + (s.get("path") or "").lstrip("/")) if s.get("path") else (s.get("root") or "/")
    desc = (f"{key} ← SFS Turbo {s['id']}  共享 {share}  → {img['mount']}"
            + ("  [只读]" if s.get("ro") else "") + ("  [会话临时凭证]" if s.get("cred") else ""))
    return {key: json.dumps({"sfsTurboMounts": [m]}, separators=(",", ":"), ensure_ascii=True)}, desc


def health_probe(img):
    """→ (探针命令, 判定方式)。health_cmd：自定义 shell，exit 0 即就绪；health：URL，沙箱内 curl 取
    HTTP 状态码，200 即就绪（网关不支持 <port>-<sid> 子域名路由，业务探针必须在沙箱内发起）。
    探针必须是「应用就绪」口（如 /readyz：应用初始化完成后才 200），/healthz 这类存活口不够。"""
    if img["health_cmd"]:
        return img["health_cmd"], "exit0"
    if img["health"]:
        return f"curl -s -o /dev/null -w '%{{http_code}}' -m 3 {img['health']}", "200"
    return "", ""


def live_probe(img):
    """→ (存活探针命令, 判定方式)：live= URL（如 /healthz），沙箱内 curl 取 HTTP 状态码，200 即「应用进程已起」——
    只用于 start_cmd 之后判「应用启动」，与就绪探针（应用就绪口）分开：就绪口在 init 之前一直 503，不能拿来判进程起来了。"""
    if img.get("live"):
        return f"curl -s -o /dev/null -w '%{{http_code}}' -m 3 {img['live']}", "200"
    return "", ""


def spawn_cmd(start_cmd):
    """start_cmd → 在沙箱内后台拉起的命令：启动命令原样写进脚本，setsid nohup 跑，stdout/stderr 进日志文件
    （不重定向的话 envd 会一直等管道关闭），命令本身立刻返回，不影响后续探针。"""
    return (f"cat > {START_SCRIPT} <<'LC_START_EOF'\n{start_cmd}\nLC_START_EOF\n"
            f"chmod +x {START_SCRIPT}; setsid nohup bash {START_SCRIPT} > {START_LOG} 2>&1 < /dev/null &\n"
            f"echo spawned")


# --pyserver-probe：aio 镜像 8091 python-server 的进程启动时刻（沙箱内 /proc/<pid>/stat 的 starttime + /proc/stat btime，
# 沙箱时钟）+ supervisord 日志里它进入 RUNNING 的那一行
PYSERVER_CMD = ("p=$(pgrep -f 'bin/python-server' | head -1); [ -n \"$p\" ] || { echo NONE; exit 0; }; "
                "awk -v b=$(awk '/btime/{print $2}' /proc/stat) -v c=$(getconf CLK_TCK) -v p=\"$p\" "
                "'{printf \"PS %d %.3f\\n\", p, b + $22/c}' /proc/$p/stat; "
                "grep 'python-server entered RUNNING' /var/log/aio-start.log 2>/dev/null | tail -1 | cut -c1-40")
PYSERVER_HEALTH_CMD = "curl -s -o /dev/null -w '%{http_code}' -m 3 http://127.0.0.1:8091/health"

# --app-probe：echo ok 后在沙箱内起一个 watcher（0.1s 粒度），记每个业务进程首次就绪的时刻（沙箱时钟）：
# 有端口的按 HTTP 应答（/health、/json/version 要 200，其余有响应即可），无端口的按 supervisord RUNNING；
# 业务就绪后脚本把 /tmp/.lc_apps.log 读回，每个应用写一行 CSV（op=app_<name>，issue=create 下发，ret=首次就绪）
APP_WATCHER = r"""cat > /tmp/.lc_apps.sh <<'LC_EOF'
#!/bin/bash
L=/tmp/.lc_apps.log; : > "$L"
code(){ curl -s -o /dev/null -w '%{http_code}' -m 1 "$1" 2>/dev/null; }
declare -A seen
PORTS="python-server:8091/health:200 nginx:8080/: nodejs-repl-server-22:8092/: mcp-server-browser:8100/: code-server:8200/: jupyter:8888/: chrome-cdp:9222/json/version:200"
SUP="nodejs-repl-server-20 nodejs-repl-server-24 tigervnc websocat dbus fcitx5 openbox autocutsel-clipboard autocutsel-primary log_tail agent-browser"
S=/tmp/.lc_sup.txt; : > "$S"
sup(){ supervisorctl -c /opt/gem/supervisord.conf status > "$S" 2>/dev/null; }   # 约 1s，放后台跑，不挡端口探测
sup &
end=$((SECONDS+150)); k=0
while [ $SECONDS -lt $end ]; do
  for kv in $PORTS; do
    name=${kv%%:*}; rest=${kv#*:}; path=${rest%%:*}; want=${rest#*:}
    [ -n "${seen[$name]:-}" ] && continue
    c=$(code "http://127.0.0.1:$path")
    if { [ -z "$want" ] && [ "$c" != 000 ]; } || { [ -n "$want" ] && [ "$c" = "$want" ]; }; then
      t=$(date +%s.%N); seen[$name]=$t; echo "$name $t port=$path code=$c" >> "$L"
    fi
  done
  if [ -s "$S" ]; then
    n=0
    for name in $SUP; do
      if [ -n "${seen[$name]:-}" ]; then n=$((n+1)); continue; fi
      if grep -qE "^$name[[:space:]]+RUNNING" "$S"; then t=$(date +%s.%N); seen[$name]=$t; echo "$name $t supervisor=RUNNING" >> "$L"; n=$((n+1)); fi
    done
    : > "$S"
    np=0; for kv in $PORTS; do nm=${kv%%:*}; [ -n "${seen[$nm]:-}" ] && np=$((np+1)); done
    if [ $np -ge 7 ] && [ $n -ge 10 ]; then echo "ALL $(date +%s.%N)" >> "$L"; exit 0; fi
  fi
  if [ $((k % 20)) -eq 10 ]; then sup & fi        # 状态类还有没凑齐的，每 2s 再查一次
  k=$((k+1)); sleep 0.1
done
echo "TIMEOUT $(date +%s.%N)" >> "$L"
LC_EOF
chmod +x /tmp/.lc_apps.sh; setsid nohup bash /tmp/.lc_apps.sh >/dev/null 2>&1 </dev/null &
echo started"""


async def _sleep_until(target_epoch):
    d = target_epoch - time.time()
    if d > 0:
        await asyncio.sleep(d)


def _ms_stats(vals):
    """毫秒级发令延迟统计：{p50, p99, max}（无样本 → None）。"""
    if not vals:
        return None
    s = sorted(vals)
    return {"p50": round(percentile(s, 50), 1), "p99": round(percentile(s, 99), 1), "max": round(s[-1], 1)}


def _issue_stats(recs, op):
    """某定速相的下发节奏：实际下发台数 / 首末下发时刻 / 实际 QPS / 发令延迟（目标时刻 → 实际下发）。"""
    ts = [r["ops"][op]["issue"] for r in recs
          if op in r["ops"] and not r["ops"][op]["status"].startswith("skipped")]
    lates = [r["ops"][op]["late"] for r in recs if op in r["ops"] and r["ops"][op]["late"] is not None]
    q = round((len(ts) - 1) / (max(ts) - min(ts)), 2) if len(ts) > 1 and max(ts) > min(ts) else None
    return {"issued": len(ts), "first_issue": min(ts) if ts else None, "last_issue": max(ts) if ts else None,
            "qps_actual": q, "late_ms": _ms_stats(lates)}


def _batch_table(bt, recs, op):
    """每批：计划时刻 / 实际下发最早最晚 / 下发延迟 max / 下发数 / 成功数 / 分位。"""
    out = []
    for b in bt:
        iss = b["issues"]
        lat = sorted(r["ops"][op]["ret"] - r["ops"][op]["issue"] for r in recs
                     if op in r["ops"] and r["ops"][op]["batch"] == b["batch"] and r["ops"][op]["status"] == "ok")
        n_all = sum(1 for r in recs if op in r["ops"] and r["ops"][op]["batch"] == b["batch"])
        out.append({"batch": b["batch"], "sched": b["sched"], "n": b["n"], "issued": len(iss),
                    "first_issue": min(iss) if iss else None, "last_issue": max(iss) if iss else None,
                    "late_ms_max": round(max(0.0, (max(iss) - b["sched"]) * 1000), 1) if iss else None,
                    "ok": len(lat), "attempted": n_all,
                    "p50": round(percentile(lat, 50), 3) if lat else None,
                    "p90": round(percentile(lat, 90), 3) if lat else None,
                    "max": round(lat[-1], 3) if lat else None})
    return out


async def _phase_wait(tasks, prog, total, rep, label, interval=20.0):
    """等一相的全部任务结束：每 interval 秒打一次在途心跳，结束后汇总未预期异常。"""
    last = time.time()
    while prog["done"] < total:
        await asyncio.sleep(0.5)
        if time.time() - last >= interval:
            last = time.time()
            rep.emit(f"  [{hms(last)}] {label} 在途：已完成 {prog['done']}/{total}")
    bad = 0
    for f in tasks:
        if f.done() and not f.cancelled() and f.exception() is not None:
            bad += 1
            if bad <= 5:
                e = f.exception()
                rep.emit(f"  ⚠ {label} 未预期异常: {type(e).__name__}: {str(e)[:120]}")
    if bad:
        rep.emit(f"  ⚠ {label} 共 {bad} 个任务未预期异常（该台后续阶段按缺失处理）")


async def _phase_sweep(sids, AS, rep, tag):
    """轮末补杀 kill 失败的台：8 并发 × 3 次尝试（5s 起指数退避）。返回仍失败的 sid。"""
    sem = asyncio.Semaphore(8)
    left = []

    async def one(sid):
        async with sem:
            found, _, exc = await _kill_retry(lambda: AS.kill(sid), 3, 5.0)
            if found is None:
                left.append(sid)
                rep.emit(f"  {tag} 补杀 {sid[:8]} 仍失败: {type(exc).__name__}: {str(exc)[:80]}")

    await asyncio.gather(*(one(s) for s in sids))
    return left


def _phase_write_meta(meta_path, meta):
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)


def _phase_excel_try(csv_path, meta_path, rep):
    try:
        import phase_excel
        out, n = phase_excel.build(csv_path, meta_path)
        rep.emit(f" XLSX -> {out}  (逐台 {n} 行)")
    except Exception as e:
        rep.emit(f" XLSX 生成失败（CSV/meta 已落盘不受影响）: {type(e).__name__}: {str(e)[:120]}")


async def _phase_round(args, img, qps, rn, n_rounds, AS, rep, emit_row):
    """一轮：镜像 img × qps × total 台，create → pause → connect → kill 四相串行。
    每台每阶段的下发/返回墙钟时刻（time.time()）即时打印并写入 CSV；返回本轮 meta（含 summarize 结果）。"""
    import phase_excel
    loop = asyncio.get_running_loop()
    total, bs, iv, gap = args.total, args.batch_size, args.batch_interval, args.phase_gap
    mount = img["mount"]
    hcmd, hkind = health_probe(img)
    init_cmd = img.get("init_cmd") or ""           # 应用初始化（如 POST /internal/v1/runtime/init）：就绪探针前同步跑一次
    start_cmd = img.get("start_cmd") or ""         # 应用启动命令（模板不带 start_cmd 时由脚本后台拉起，如 uvicorn）
    lcmd, lkind = live_probe(img)                  # 存活探针（如 /healthz）：start_cmd 之后判「应用进程已起」
    md, md_desc = storage_metadata(img)            # create 时注入的 SFS Turbo / OBS 挂载 metadata（每台 create 都带）
    sfs_tpl = "{idx" in str(img["sfs"].get("path") or "") or "{idx" in str(img.get("mount") or "")

    def md_for(i):
        """每台的存储 metadata：sfs_path / mount 里的 {idx}（台序号，1 起）/ {idx0}（0 起）按台展开——每台挂自己的 Turbo 子路径
        （如 --sfs-path "/beike_anzhu/test{idx}" → 第 1 台 /beike_anzhu/test1）；没占位符时所有台共用 md。"""
        if not sfs_tpl:
            return md
        im = dict(img)
        im["sfs"] = dict(img["sfs"])
        if img["sfs"].get("path"):
            im["sfs"]["path"] = img["sfs"]["path"].format(idx=i + 1, idx0=i)
        if img.get("mount"):
            im["mount"] = img["mount"].format(idx=i + 1, idx0=i)
        return storage_metadata(im)[0]
    keep_mem = None if not args.pause_drop_memory else False
    # e2b 2.42.0：AsyncSandbox.pause(sandbox_id) 为静态方法（经 class_method_variant 转到 _cls_pause），
    # 按 sid 暂停无需先 connect；旧版 SDK 没有静态入口 → 退化为 connect(sid) 后再 pause（connect 不计入 pause 耗时）
    pause_static = hasattr(AS, "_cls_pause")
    assessed = qps == PHASE_ASSESS_QPS
    # --phases：本轮跑哪几相（默认四相全跑；如 "create,kill" 只测 create→kill，pause/connect 整相跳过不记行）
    phases = [p.strip() for p in str(getattr(args, "phases", "create,pause,connect,kill")).split(",") if p.strip()]
    bad_ph = [p for p in phases if p not in ("create", "pause", "connect", "kill")]
    if bad_ph or "create" not in phases or "kill" not in phases:
        raise SystemExit(f"--phases 只接受 create/pause/connect/kill 的逗号组合且必须含 create 与 kill，收到 {args.phases!r}")
    do_pause_, do_connect_ = "pause" in phases, "connect" in phases
    t_round = time.time()
    n_b = math.ceil(total / bs)
    rep.emit("═" * 72)
    rep.emit(f"[{hms(t_round)}] 第 {rn}/{n_rounds} 轮：镜像 {img['name']}（{img['ref']}）× {qps} QPS × {total} 台"
             + ("  【考核轮】" if assessed else ""))
    rep.emit(f"  挂载点 {mount or '未配置（挂载阶段记 skipped，create→挂载完成 无法统计）'}"
             f"  就绪探针 {hcmd or '未配置（就绪阶段记 skipped，create→业务就绪 无法统计）'}")
    if start_cmd:
        rep.emit(f"  应用启动（脚本后台拉起）{start_cmd}  存活探针 {lcmd or '未配置'}")
    if init_cmd:
        rep.emit(f"  应用初始化 {init_cmd}")
    rep.emit(f"  存储挂载 {md_desc or '未配置（create 不带存储 metadata，只能探到模板自带的挂载）'}"
             + ("  ← 每台按 {idx}(1 起)/{idx0} 展开，各挂自己的子路径" if sfs_tpl else ""))
    rep.emit(f"  预估：create 下发 {total / qps:.0f}s + pause {n_b} 批×{iv:g}s + connect 下发 {total / qps:.0f}s + "
             f"kill {n_b} 批×{iv:g}s + 3×间隔 {gap:g}s ≈ "
             f"{(2 * total / qps + 2 * n_b * iv + 3 * gap) / 60:.1f} 分钟（不含各相尾部在途）")

    def mk(i):
        return {"round": rn, "image": img["name"], "ref": img["ref"], "qps": qps, "idx": i, "sid": "", "ops": {}}

    recs = [mk(i) for i in range(total)]

    def put(rec, op, issue, ret, status, detail="", sched=None, late=None, batch=""):
        rec["ops"][op] = {"issue": issue, "ret": ret, "status": status, "detail": detail,
                          "batch": batch, "sched": sched, "late": late}
        skip = status.startswith("skipped")
        emit_row({"round": rn, "image": img["name"], "ref": img["ref"], "qps": qps,
                  "idx": rec["idx"], "sid": rec["sid"] or "-", "op": op,
                  "issue_ts": "" if skip else f"{issue:.6f}",      # µs：CSV 重建的汇总与轮末内存汇总一致
                  "ret_ts": "" if skip else f"{ret:.6f}",
                  "elapsed": -1 if (skip or status != "ok") else round(ret - issue, 3),
                  "status": status, "detail": detail,
                  "sched_ts": f"{sched:.6f}" if sched else "",
                  "late_ms": round(late, 1) if late is not None else "", "batch": batch})

    def skip(rec, op, why):
        put(rec, op, 0, 0, f"skipped({why})")

    def stage_txt(rec, op):
        t = rec["ops"].get(op)
        if not t:
            return f"{STAGE_LABEL[op]} —"
        if t["status"] != "ok":
            if not t["issue"]:                      # skipped：没有下发/返回时刻
                return f"{STAGE_LABEL[op]} {t['status']}"
            return (f"{STAGE_LABEL[op]} {hms(t['issue'])}→{hms(t['ret'])} {t['status']}"
                    + (f" {t['detail'][:120]}" if t["detail"] else ""))
        return (f"{STAGE_LABEL[op]} {hms(t['issue'])}→{hms(t['ret'])} {t['ret'] - t['issue']:.3f}s"
                + (f"({t['detail']})" if t["detail"] else ""))

    def cum(rec, a, b):
        ta, tb = rec["ops"].get(a), rec["ops"].get(b)
        if ta and tb and ta["status"] == "ok" and tb["status"] == "ok":
            return f"{tb['ret'] - ta['issue']:.3f}s"
        return "—"

    def tag(rec):
        return f"[R{rn} {img['name']} qps{qps} #{rec['idx']:05d}] {(rec['sid'] or '-')[:8]}"

    async def probe(sb, cmd, timeout=15):
        """跑一条探针命令（user=root, cwd=/root）→ (stdout, "") 或 (None, 错误串)。"""
        try:
            r = await sb.commands.run(cmd, user="root", cwd="/root", timeout=timeout)
            return r.stdout or "", ""
        except Exception as e:
            return None, f"{type(e).__name__}: {exc_detail(e, 300)}"

    async def run_init(sb, cmd):
        """应用初始化命令（如 POST /internal/v1/runtime/init）同步跑一次 → 简短结果串（init 耗时 + 退出码 / 末行输出）。
        失败只记录不中断：之后照样轮询就绪探针，由探针判定；超时上限 = max(60, --ready-timeout)。"""
        t0 = time.time()
        try:
            r = await sb.commands.run(cmd, user="root", cwd="/root", timeout=max(60, args.ready_timeout))
            tail = [l.strip() for l in (r.stdout or "").splitlines() if l.strip()]
            s = f"init {time.time() - t0:.3f}s"
            if r.exit_code:
                s += f" exit{r.exit_code}"
            return s + (f" {tail[-1][:40]}" if tail else "")
        except Exception as e:
            return f"init {time.time() - t0:.3f}s 失败({type(e).__name__})"

    async def pyserver_probe(rec, sb):
        """--pyserver-probe：python-server(8091) 的进程启动时刻（沙箱时钟）→ CSV 多两行：
        pyserver_start（issue=ret=进程启动时刻，detail 记 pid / supervisord 日志行）、
        pyserver_ready（issue=进程启动时刻，ret=pyserver_health 段首次 200，elapsed=启动→就绪）。
        另有 pyserver_health 段（echo ok 后轮询 /health 首次 200，issue/ret 为测试机时钟）。"""
        out, err = await probe(sb, PYSERVER_CMD, timeout=15)
        m = re.search(r"^PS (\d+) ([\d.]+)", out or "", re.M)
        if not m:
            put(rec, "pyserver_start", time.time(), time.time(), "fail(未找到python-server进程)", (out or err or "")[:120])
            return
        pid, t_ps = m.group(1), float(m.group(2))
        log = [l for l in (out or "").splitlines() if "entered RUNNING" in l]
        put(rec, "pyserver_start", t_ps, t_ps, "ok", f"pid={pid} clock=sandbox" + (f" log={log[0][:23]}" if log else ""))
        t_ready = (rec["ops"].get("pyserver_health") or {}).get("ret") if rec["ops"].get("pyserver_health", {}).get("status") == "ok" else None
        if t_ready:
            put(rec, "pyserver_ready", t_ps, t_ready, "ok", f"pid={pid} 启动→/health200 clock=sandbox")
        else:
            c, _ = await probe(sb, "curl -s -o /dev/null -w '%{http_code}' -m 3 http://127.0.0.1:8091/health")
            code = (c or "").strip() or "err"
            put(rec, "pyserver_ready", t_ps, time.time(), "ok" if code == "200" else "fail(health非200)",
                f"pid={pid} 此刻/health={code}（live 未指向 8091/health，近似值）")

    async def app_probe_read(rec, sb):
        """--app-probe：读回沙箱内 watcher 的 /tmp/.lc_apps.log（每行 `name epoch src`），每个应用一行 CSV：
        op=app_<name>，issue=create 下发（测试机时钟），ret=首次就绪（沙箱时钟，与测试机偏差 ~20ms），elapsed=create→该应用就绪。"""
        t_create = (rec["ops"].get("create") or {}).get("issue")
        # watcher 是 0.1s 一轮、逐个 curl，业务就绪那一刻它的日志可能还没写全：读到 7 个端口应用 + 状态类应用都有，或连续 3 次不再增长为止（最多 ~6s）
        out, prev_n, flat = "", -1, 0
        for _ in range(12):
            out, err = await probe(sb, "cat /tmp/.lc_apps.log 2>/dev/null", timeout=15)
            lines = [l for l in (out or "").splitlines() if l.split(" ", 1)[0] not in ("ALL", "TIMEOUT", "started")]
            n_port = sum(1 for l in lines if "port=" in l)
            n_sup = sum(1 for l in lines if "supervisor=" in l)
            if ("ALL" in (out or "")) or (n_port >= 7 and n_sup >= 7) or (len(lines) == prev_n and lines):
                flat += 1
                if flat >= 4 or "ALL" in (out or "") or (n_port >= 7 and n_sup >= 7):
                    break
            else:
                flat = 0
            prev_n = len(lines)
            await asyncio.sleep(0.5)
        rows = []
        for ln in (out or "").splitlines():
            f = ln.split(" ", 2)
            if len(f) >= 2 and f[0] not in ("ALL", "TIMEOUT", "started") and t_create:
                try:
                    t_ready = float(f[1])
                except ValueError:
                    continue
                put(rec, f"app_{f[0]}", t_create, t_ready, "ok", f"clock=sandbox {f[2] if len(f) > 2 else ''}".strip())
                rows.append((f[0], t_ready - t_create))
        if not rows:
            put(rec, "app_probe", time.time(), time.time(), "fail(未读到watcher日志)", (out or err or "")[:120])
        return rows

    async def poll(rec, sb, op, cmd, check, init="", t_issue=None, pre=""):
        """轮询探针直到命中：issue=进入即发首次（t_issue 给了则以它为 issue，如启动命令下发时刻），ret=首次命中；
        detail 记轮询次数（>1 时）。分辨率 ≤ 一个 --probe-interval + 命令自身耗时。
        init 非空时先同步跑应用初始化（耗时计入本段，detail 前缀记 init 结果）；pre = detail 的固定前缀（如 spawn 耗时）。"""
        t0 = time.time() if t_issue is None else t_issue
        n, err = 0, ""
        if init:
            pre = await run_init(sb, init)
        while True:
            n += 1
            out, err = await probe(sb, cmd)
            if out is not None and check(out):
                put(rec, op, t0, time.time(), "ok", " ".join(x for x in (pre, f"poll{n}" if n > 1 else "") if x))
                return True
            if time.time() - t0 > args.ready_timeout:
                put(rec, op, t0, time.time(), "timeout", f"{pre} {n}次轮询未命中 {err}"[:300])
                return False
            await asyncio.sleep(args.probe_interval)

    async def chain(kind, rec, sched_epoch, prog):
        """create 链：create→echo ok→挂载探测→[应用启动]→[应用初始化]→业务就绪；connect 链：connect→同几步（后几段记 resume_*）。
        connect 链默认不重新启动/初始化（keep_memory 内存快照恢复后应用进程与状态都在，只探就绪）；--pause-drop-memory
        冷启动、--start-on-resume / --init-on-resume 时才重跑 start_cmd / init_cmd。每段 issue=调用前最后一个打点、
        ret=成功返回第一个打点；create/connect 返回后马上下发 echo（中间无 await）。"""
        first = kind
        reinit = kind == "create" or keep_mem is False or args.init_on_resume
        restart = kind == "create" or keep_mem is False or args.start_on_resume or (reinit and bool(start_cmd))
        _, e_op, m_op, s_op, r_op = CHAIN_CREATE if kind == "create" else CHAIN_CONNECT
        try:
            t_issue = time.time()
            late = max(0.0, (t_issue - sched_epoch) * 1000)    # 墙钟与事件循环时钟分辩率不同，可能出现 −µs 级噪声
            try:
                if kind == "create":
                    sb = await AS.create(template=rec["ref"], timeout=args.ops_timeout, metadata=md_for(rec["idx"]) or None)
                    rec["sid"] = sb.sandbox_id
                else:
                    sb = await AS.connect(rec["sid"], timeout=args.ops_timeout)
            except Exception as e:
                put(rec, first, t_issue, time.time(), f"fail({type(e).__name__})", exc_detail(e), sched_epoch, late)
                rep.emit(f"{tag(rec)} {stage_txt(rec, first)}")
                return
            put(rec, first, t_issue, time.time(), "ok", "", sched_epoch, late)
            t0 = time.time()                               # create/connect 返回 → 立刻下发 echo
            att, err, out = 0, "", None
            while True:
                att += 1
                out, err = await probe(sb, "echo ok")
                if out is not None and out.strip() == "ok":
                    put(rec, e_op, t0, time.time(), "ok", f"attempt{att}" if att > 1 else "")
                    break
                if time.time() - t0 > args.ready_timeout:
                    put(rec, e_op, t0, time.time(), "timeout", f"{att}次尝试未通 {err}"[:300])
                    break
                await asyncio.sleep(args.probe_interval)
            if rec["ops"][e_op]["status"] != "ok":
                for op in (m_op, s_op, r_op):
                    skip(rec, op, "echo未通")
            elif mount:
                if not await poll(rec, sb, m_op, MOUNTINFO_CMD, lambda s: mountinfo_hit(s, mount)):
                    for op in (s_op, r_op):
                        skip(rec, op, "挂载未命中")
            else:
                skip(rec, m_op, "未配置挂载点")
            # --app-probe：echo ok 后立刻在沙箱内起 watcher，记每个业务进程首次就绪时刻（业务就绪后读回，CSV 记 app_<name>）
            if kind == "create" and args.app_probe and rec["ops"][e_op]["status"] == "ok":
                t_w = time.time()
                await probe(sb, APP_WATCHER, timeout=20)
                put(rec, "app_watcher", t_w, time.time(), "ok", "watcher started（此前的就绪只能记到此刻）")
            # --pyserver-probe：8091 python-server 的 /health 首次 200（热快照没有启动段，单独探；CSV 记 pyserver_health）
            if kind == "create" and args.pyserver_probe and rec["ops"][e_op]["status"] == "ok":
                await poll(rec, sb, "pyserver_health", PYSERVER_HEALTH_CMD, lambda s: s.strip() == "200")
            # 应用启动：模板不带 start_cmd 时由脚本在沙箱内后台拉起应用，存活探针首次 200 记「应用启动」
            if not rec["ops"].get(s_op):
                if not start_cmd:
                    skip(rec, s_op, "未配置启动命令")
                elif not restart:
                    skip(rec, s_op, "内存快照恢复应用仍在")
                else:
                    t_s = time.time()
                    out, err = await probe(sb, spawn_cmd(start_cmd), timeout=20)
                    if out is None:
                        put(rec, s_op, t_s, time.time(), "fail(启动命令)", f"后台拉起失败 {err}"[:150])
                    else:
                        await poll(rec, sb, s_op, lcmd, lambda s: s.strip() == "200", t_issue=t_s,
                                   pre=f"spawn {time.time() - t_s:.3f}s")
            st = rec["ops"].get(s_op)
            if st and st["status"] != "ok" and not st["status"].startswith("skipped"):
                skip(rec, r_op, "应用未启动")           # 进程都没起，init/就绪探针没有意义，不再空等 --ready-timeout
            if not rec["ops"].get(r_op) and hcmd:
                check = (lambda s: True) if hkind == "exit0" else (lambda s: s.strip() == "200")
                await poll(rec, sb, r_op, hcmd, check, init=init_cmd if reinit else "")
            elif not rec["ops"].get(r_op):
                skip(rec, r_op, "未配置就绪探针")
            py_txt = ""
            if kind == "create" and args.app_probe and rec["ops"].get(r_op, {}).get("status") == "ok":
                apps = await app_probe_read(rec, sb)             # CSV 每个应用一行 app_<name>（create → 该应用就绪）
                if apps:
                    last = max(apps, key=lambda x: x[1])
                    py_txt += f" | 最后就绪 {last[0]} +{last[1]:.3f}s"
            if kind == "create" and args.pyserver_probe and rec["ops"].get(r_op, {}).get("status") == "ok":
                await pyserver_probe(rec, sb)              # CSV 多两行 pyserver_start / pyserver_ready（8091 python-server）
                pr = rec["ops"].get("pyserver_ready")
                if pr and pr["status"] == "ok":
                    py_txt = f" | py-server 启动→就绪 {pr['ret'] - pr['issue']:.3f}s"
            rep.emit(f"{tag(rec)} {stage_txt(rec, first)} | {stage_txt(rec, e_op)} | {stage_txt(rec, m_op)} | "
                     f"{stage_txt(rec, s_op)} | {stage_txt(rec, r_op)} | {first}→挂载完成 {cum(rec, first, m_op)}  "
                     f"{first}→业务就绪 {cum(rec, first, r_op)}{py_txt}")
        finally:
            prog["done"] += 1

    async def do_pause(rec, target, bno, stat, prog):
        t_issue = time.time()
        late = max(0.0, (t_issue - target) * 1000)
        stat["issues"].append(t_issue)
        att = 0
        try:
            while True:
                att += 1
                try:
                    if pause_static:
                        await (AS.pause(rec["sid"]) if keep_mem is None
                               else AS.pause(rec["sid"], keep_memory=keep_mem))
                    else:
                        sb = await AS.connect(rec["sid"])
                        await (sb.pause() if keep_mem is None else sb.pause(keep_memory=keep_mem))
                    put(rec, "pause", t_issue, time.time(), "ok",
                        f"attempt{att}" if att > 1 else "", target, late, bno)
                    break
                except Exception as e:
                    if att > args.pause_retry:
                        put(rec, "pause", t_issue, time.time(), f"fail({type(e).__name__})",
                            exc_detail(e), target, late, bno)
                        break
                    await asyncio.sleep(0.5)
        finally:
            prog["done"] += 1
        rep.emit(f"{tag(rec)} pause(批{bno}) {stage_txt(rec, 'pause')}")

    async def do_kill(rec, target, bno, stat, prog):
        t_issue = time.time()
        late = max(0.0, (t_issue - target) * 1000)
        stat["issues"].append(t_issue)
        try:
            found, att_k, exc = await _kill_retry(lambda: AS.kill(rec["sid"]), args.kill_retry + 1, 0.5)
            if exc is None:
                put(rec, "kill", t_issue, time.time(), "ok",
                    " ".join(x for x in (f"attempt{att_k}" if att_k > 1 else "",
                                         "" if found else "not_found") if x),
                    target, late, bno)
            else:
                put(rec, "kill", t_issue, time.time(), f"fail({type(exc).__name__})",
                    exc_detail(exc), target, late, bno)
        except Exception as e:                              # 不应有，兜底保证行与计数完整
            put(rec, "kill", t_issue, time.time(), f"fail({type(e).__name__})", exc_detail(e),
                target, late, bno)
        finally:
            prog["done"] += 1
        rep.emit(f"{tag(rec)} kill(批{bno}) {stage_txt(rec, 'kill')}")

    async def batch_phase(op, label, idx_from, targets, doer):
        """pause/kill 的批量下发：一次 bs 台、每 iv 秒一批。开环=按固定节拍不等上一批；
        闭环=上一批全部返回后再等 iv 秒。返回 (bt, 相 meta)。"""
        batches = [targets[i:i + bs] for i in range(0, len(targets), bs)]
        closed = args.batch_mode == "closed"
        t_start = time.time()
        rep.emit(f"[{hms(t_start)}] ── 相 {idx_from}/4 {label}：{len(targets)} 台，一次 {min(bs, len(targets))} 台、"
                 f"间隔 {iv:g}s，共 {len(batches)} 批（{'闭环：上一批全部返回后再等间隔' if closed else '开环：不等上一批返回'}）──")
        prog = {"done": 0}
        bt, tasks = [], []
        next_t = time.time() + 1.0
        for b, batch in enumerate(batches):
            await _sleep_until(next_t)
            target = next_t
            stat = {"batch": b + 1, "sched": target, "issues": [], "n": len(batch)}
            bt.append(stat)
            new = [loop.create_task(doer(rec, target, b + 1, stat, prog)) for rec in batch]
            tasks += new
            if closed:
                await asyncio.gather(*new)
                next_t = time.time() + iv
            else:
                next_t = t_start + 1.0 + (b + 1) * iv
        await _phase_wait(tasks, prog, len(targets), rep, label)
        return bt, {"t_start": t_start, "t_end": time.time(), "n_batches": len(batches),
                    "batch_size": bs, "batch_interval": iv, "batch_mode": args.batch_mode,
                    "issued": _issue_stats(targets, op)}

    # ── 相 1：create（开环定速）→ 每台 echo ok → 挂载探测 → 应用启动 → 应用初始化 → 业务就绪 ──
    prog = {"done": 0}
    t0c = time.time() + 3.0
    rep.emit(f"[{hms(time.time())}] ── 相 1/4 create：开环 {qps} QPS 下发 {total} 台，T0 {hms(t0c)} ──")
    tasks = []
    for i in range(total):
        await _sleep_until(t0c + i / qps)
        tasks.append(loop.create_task(chain("create", recs[i], t0c + i / qps, prog)))
    await _phase_wait(tasks, prog, total, rep, "create")
    ph_create = {"t0": t0c, "t_end": time.time(), "issued": _issue_stats(recs, "create")}
    live = [r for r in recs if r["sid"]]
    n_ok_create = sum(1 for r in live if r["ops"]["create"]["status"] == "ok")
    rep.emit(f"[{hms(time.time())}] 相 1 完成：create 成功 {n_ok_create}/{total}，"
             f"墙钟 {ph_create['t_end'] - t0c:.1f}s；间隔 {gap:g}s 后进相 2")
    await asyncio.sleep(gap)

    # ── 相 2：pause（一次 bs 台、每 iv 秒一批）──（--phases 不含 pause 时整相跳过，不记 skipped 行）
    bt_p, ph_pause = [], None
    if do_pause_:
        bt_p, ph_pause = await batch_phase("pause", "pause", 2, live, do_pause)
        n_pause_ok = sum(1 for r in live if r["ops"].get("pause", {}).get("status") == "ok")
        rep.emit(f"[{hms(time.time())}] 相 2 完成：pause 成功 {n_pause_ok}/{len(live)}，"
                 f"墙钟 {ph_pause['t_end'] - ph_pause['t_start']:.1f}s；间隔 {gap:g}s 后进相 3")
        await asyncio.sleep(gap)
    else:
        rep.emit(f"[{hms(time.time())}] 相 2 pause：按 --phases 跳过（未测）")
    # ── 相 3：connect（开环定速）→ 每台 echo ok → 挂载探测 → 业务就绪 ──（--phases 不含 connect 时跳过；
    #    pause 被跳过而 connect 要跑时，对象 = 全部 create 成功台）
    ph_connect = None
    if do_connect_:
        cands = [r for r in live if (not do_pause_) or r["ops"].get("pause", {}).get("status") == "ok"]
        for r in live:
            if r not in cands:
                skip(r, "connect", "pause未成功")
        prog = {"done": 0}
        t0r = time.time() + 3.0
        rep.emit(f"[{hms(time.time())}] ── 相 3/4 connect：开环 {qps} QPS 下发 {len(cands)} 台，T0 {hms(t0r)} ──")
        tasks = []
        for i, rec in enumerate(cands):
            await _sleep_until(t0r + i / qps)
            tasks.append(loop.create_task(chain("connect", rec, t0r + i / qps, prog)))
        await _phase_wait(tasks, prog, len(cands), rep, "connect")
        ph_connect = {"t0": t0r, "t_end": time.time(), "issued": _issue_stats(cands, "connect")}
        rep.emit(f"[{hms(time.time())}] 相 3 完成：connect 成功 "
                 f"{sum(1 for r in cands if r['ops'].get('connect', {}).get('status') == 'ok')}/{len(cands)}，"
                 f"墙钟 {ph_connect['t_end'] - t0r:.1f}s；间隔 {gap:g}s 后进相 4")
        await asyncio.sleep(gap)
    else:
        rep.emit(f"[{hms(time.time())}] 相 3 connect：按 --phases 跳过（未测）")

    # ── 相 4：kill（一次 bs 台、每 iv 秒一批），轮末补杀 ──
    bt_k, ph_kill = await batch_phase("kill", "kill", 4, live, do_kill)
    kill_fail = [r["sid"] for r in live if r["ops"].get("kill", {}).get("status") != "ok"]
    n_kill_ok = len(live) - len(kill_fail)
    if kill_fail:
        rep.emit(f"[{hms(time.time())}] kill 失败 {len(kill_fail)} 台，轮末补杀（8 并发 × 3 次）…")
    leaked = await _phase_sweep(kill_fail, AS, rep, "轮末") if kill_fail else []
    if leaked:
        rep.emit(f"⚠ 本轮泄漏 {len(leaked)} 台（沙箱 TTL {args.ops_timeout}s 后平台自动销毁）: "
                 + ", ".join(s[:8] for s in leaked))
    rep.emit(f"[{hms(time.time())}] 相 4 完成：kill 成功 {n_kill_ok}/{len(live)}"
             f"（成功率 {n_kill_ok / len(live) * 100 if live else 0:.2f}%），"
             f"墙钟 {ph_kill['t_end'] - ph_kill['t_start']:.1f}s")

    t_end = time.time()
    return {"round": rn, "n_rounds": n_rounds, "image": img["name"], "ref": img["ref"], "qps": qps,
            "total": total, "mount": mount, "health": img["health_cmd"] or img["health"], "init": init_cmd,
            "start": start_cmd, "live": img.get("live") or "",
            "assessed": assessed, "t_start": t_round, "t_end": t_end, "wall_s": round(t_end - t_round, 1),
            "phases": {"create": ph_create, "pause": ph_pause or {}, "connect": ph_connect or {}, "kill": ph_kill},
            "phases_run": phases,
            "batches": {"pause": _batch_table(bt_p, live, "pause"), "kill": _batch_table(bt_k, live, "kill")},
            "summary": phase_excel.summarize(recs, args.sla, assessed),
            "swept": [s for s in kill_fail if s not in leaked], "leaked": leaked}


async def _phase_main(args, images, rep, csv_path, meta_path):
    """分相串行主控（单进程单事件循环，镜像 × QPS 逐轮串行）。每轮结束即落 meta.json、打逐轮汇总并重建
    Excel（中途断了也保有已完成轮次的报告）。返回 meta。"""
    from e2b import AsyncSandbox
    loop = asyncio.get_running_loop()
    lag, stop = [], asyncio.Event()
    mon = loop.create_task(_lag_monitor(loop, stop, lag))
    fh = open(csv_path, "w", newline="", encoding="utf-8-sig")
    wr = csv.DictWriter(fh, fieldnames=PHASE_COLS, extrasaction="ignore")
    wr.writeheader()
    fh.flush()
    n_rows = [0]
    # 报错单独落一份 errors.csv：所有非 ok、非 skipped 的阶段行（状态 + 平台/SDK 返回的原始信息），逐行落盘
    err_path = os.path.splitext(csv_path)[0] + ".errors.csv"
    fe = open(err_path, "w", newline="", encoding="utf-8-sig")
    we = csv.DictWriter(fe, fieldnames=PHASE_COLS + ["wall_time"], extrasaction="ignore")
    we.writeheader()
    fe.flush()
    n_err = [0]

    def emit_row(r):
        wr.writerow(r)
        fh.flush()                       # 逐行落盘，中途异常也保住已测台的数据
        n_rows[0] += 1
        if r.get("status") and r["status"] != "ok" and not str(r["status"]).startswith("skipped"):
            x = dict(r); x["wall_time"] = time.strftime("%Y-%m-%d %H:%M:%S")
            we.writerow(x)
            fe.flush()
            n_err[0] += 1

    plan = [(im, q) for im in images for q in args.qps_list]
    meta = {"run_at": time.strftime("%Y-%m-%d %H:%M:%S"), "cmd": " ".join(sys.argv),
            "images": images,
            "plan": [{"round": i + 1, "image": im["name"], "ref": im["ref"], "qps": q}
                     for i, (im, q) in enumerate(plan)],
            "params": {"qps_list": args.qps_list, "total": args.total, "batch_size": args.batch_size,
                       "batch_interval": args.batch_interval, "batch_mode": args.batch_mode,
                       "phase_gap": args.phase_gap, "probe_interval": args.probe_interval,
                       "sla": args.sla, "assess_qps": PHASE_ASSESS_QPS, "ops_timeout": args.ops_timeout,
                       "ready_timeout": args.ready_timeout, "pause_retry": args.pause_retry,
                       "kill_retry": args.kill_retry, "pause_keep_memory": not args.pause_drop_memory,
                       "phases": args.phases,
                       "mount_point": args.mount_point, "health_url": args.health_url,
                       "health_cmd": args.health_cmd, "init_cmd": args.init_cmd,
                       "init_on_resume": args.init_on_resume, "start_cmd": args.start_cmd,
                       "pyserver_probe": args.pyserver_probe, "app_probe": args.app_probe,
                       "start_on_resume": args.start_on_resume, "live_url": args.live_url,
                       "storage_key": args.storage_key,
                       "sfs_id": args.sfs_id, "sfs_root": args.sfs_root, "sfs_path": args.sfs_path,
                       "sfs_ro": args.sfs_ro, "sfs_cred": args.sfs_cred},
            "rounds": [], "leaked": []}
    rep.emit(f"\n[{time.strftime('%H:%M:%S')}] === 分相串行：{len(images)} 个镜像 × QPS {args.qps_list} → "
             f"{len(plan)} 轮，每轮 {args.total} 台 ===")
    for i, (im, q) in enumerate(plan, 1):
        _, sdesc = storage_metadata(im)
        rep.emit(f"  第 {i} 轮：{im['name']}（{im['ref']}）× {q} QPS × {args.total} 台"
                 + ("  【考核轮】" if q == PHASE_ASSESS_QPS else "")
                 + f"  挂载 {im['mount'] or '—'}  就绪探针 {im['health_cmd'] or im['health'] or '—'}"
                 + ("  启动命令 已配（脚本后台拉起）" if im.get("start_cmd") else "")
                 + ("  应用初始化 已配" if im.get("init_cmd") else "")
                 + (f"  存储 {sdesc}" if sdesc else ""))
    if args.phases.replace(" ", "") != "create,pause,connect,kill":
        rep.emit(f"  ⚠ 按 --phases 只跑 {args.phases}，未选的相整相跳过、不记行（汇总里对应指标为 —/0）")
    rep.emit(f"  pause/kill：一次 {args.batch_size} 台、间隔 {args.batch_interval:g}s（{args.batch_mode} 环）；"
             f"相间隔 {args.phase_gap:g}s；探针轮询 {args.probe_interval:g}s；SLA p90<{args.sla:g}s"
             f"（考核 {PHASE_ASSESS_QPS} QPS 轮的 create→挂载完成 / pause / connect→挂载完成）")
    rate_min = args.batch_size / args.batch_interval * 60
    if rate_min > 1000:
        rep.emit(f"  ⚠ 批量节奏 {args.batch_size}/{args.batch_interval:g}s ≈ {rate_min:.0f} 次/分钟，"
                 f"贴着账号级 pause+kill ≈1200 次/滚动分钟 的配额，大量 429 时改 --batch-interval 10")
    try:
        for rn, (img, qps) in enumerate(plan, 1):
            lag_i0 = len(lag)
            rm = await _phase_round(args, img, qps, rn, len(plan), AsyncSandbox, rep, emit_row)
            rm["lag_ms"] = _lag_stats(lag[lag_i0:])
            meta["rounds"].append(rm)
            meta["leaked"] = [s for r in meta["rounds"] for s in r.get("leaked", [])]
            _phase_write_meta(meta_path, meta)
            try:
                import phase_excel
                for ln in phase_excel.round_lines(rm):
                    rep.emit(ln)
            except Exception as e:
                rep.emit(f"逐轮汇总失败: {type(e).__name__}: {str(e)[:120]}")
            if not args.excel_final_only and rn < len(plan):
                _phase_excel_try(csv_path, meta_path, rep)      # 末轮的 Excel 由 main 收尾统一生成
    finally:
        stop.set()
        await mon
        fh.flush()
        fh.close()
        fe.flush()
        fe.close()
        meta["rows"] = n_rows[0]
        meta["errors_csv"] = err_path
        meta["error_rows"] = n_err[0]
        meta["lag_ms"] = _lag_stats(lag)
        _phase_write_meta(meta_path, meta)
        rep.emit(f" ERR  -> {err_path}  ({n_err[0]} 行报错，含平台/SDK 返回的原始信息)" if n_err[0]
                 else f" ERR  -> {err_path}  (0 行，无报错)")
        try:                                                      # 6 轮汇总表（含发令器自检/泄漏）进 TXT 报告
            import phase_excel
            for ln in phase_excel.summary_lines(csv_path, meta_path):
                rep.emit(ln)
        except Exception as e:
            lg = meta["lag_ms"]
            rep.emit(f"全程汇总失败: {type(e).__name__}: {str(e)[:120]}")
            rep.emit(f"发令器事件循环延迟：p99 {lg['p99']}ms / max {lg['max']}ms"
                     + ("  ⚠ 发令器可能饱和，读数含客户端排队" if lg["p99"] > 50 else "  （未饱和）"))
            if meta["leaked"]:
                rep.emit(f"⚠ 全程泄漏 {len(meta['leaked'])} 台（TTL 兜底）: "
                         + ", ".join(s[:8] for s in meta["leaked"]))
    return meta


def run_phase(args, images, rep, csv_path, meta_path):
    """phase 模式入口：CSV 逐行落盘，meta.json 每轮刷新，Excel 每轮重建（--excel-final-only 则只在收尾）。"""
    return asyncio.run(_phase_main(args, images, rep, csv_path, meta_path))


def print_op_stats(rows, rep):
    rep.emit(f"\n{'操作':<15}{'n':>4}{'min':>8}{'p50':>8}{'p90':>8}{'p95':>8}"
             f"{'max':>8}{'mean':>8}  失败/其他")
    for op in OPS_ORDER:
        sub = [r for r in rows if r["op"] == op]
        if not sub:
            continue
        ok = sorted(r["elapsed"] for r in sub
                    if r["status"] == "ok" and r["elapsed"] >= 0)
        others = {}
        for r in sub:
            if r["status"] != "ok":
                others[r["status"]] = others.get(r["status"], 0) + 1
        note = ", ".join(f"{k} x{v}" for k, v in others.items()) or "-"
        if not ok:
            rep.emit(f"{op:<15}{0:>4}{'-':>8}{'-':>8}{'-':>8}{'-':>8}{'-':>8}"
                     f"{'-':>8}  {note}")
            continue
        rep.emit(f"{op:<15}{len(ok):>4}{ok[0]:>8.2f}{percentile(ok, 50):>8.2f}"
                 f"{percentile(ok, 90):>8.2f}{percentile(ok, 95):>8.2f}"
                 f"{ok[-1]:>8.2f}{st.mean(ok):>8.2f}  {note}")


def save_csv(rows, path):
    cols = ["phase", "idx", "sid", "op", "elapsed", "status", "off", "detail"]
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def _patch_e2b_errors():
    """给 e2b SDK 抛出的 API 异常补上原始响应字段。
    SDK 2.42 的 handle_api_exception(res) 只把状态码 + body 里的 message 拼成一段文本，异常对象上没有
    status_code / request_id / body / headers；这里把它包一层，抛出前把生成客户端的 Response（status_code、content、
    headers）挂到异常上，exc_detail() 再统一写进 CSV。SDK 结构对不上就静默跳过，不影响测试。"""
    try:
        import e2b.api as _api
    except Exception:  # noqa: BLE001
        return False
    orig = getattr(_api, "handle_api_exception", None)
    if orig is None or getattr(orig, "_lifecycle_patched", False):
        return getattr(orig, "_lifecycle_patched", False)

    def wrapped(res, *a, **kw):
        exc = orig(res, *a, **kw)
        try:
            sc = getattr(res, "status_code", None)
            hdrs = getattr(res, "headers", None)
            content = getattr(res, "content", None)
            if sc is not None:
                exc.status_code = sc
            if hdrs is not None:
                h = {str(k): str(v) for k, v in dict(hdrs).items() if str(k).lower() != "set-cookie"}   # WAF 会话 cookie 没用，不记
                exc.headers = h
                low = {k.lower(): v for k, v in h.items()}
                exc.request_id = (low.get("x-request-id") or low.get("request-id") or low.get("x-ms-request-id")
                                  or low.get("x-kong-request-id") or low.get("x-envoy-request-id"))
            if content not in (None, b"", ""):
                exc.body = content.decode("utf-8", "replace") if isinstance(content, bytes) else str(content)
        except Exception:  # noqa: BLE001
            pass
        return exc
    wrapped._lifecycle_patched = True
    wrapped._orig = orig
    _api.handle_api_exception = wrapped
    # 已经 from e2b.api import handle_api_exception 的模块（sandbox_api / paginator 等）持有旧引用，一并替换
    import importlib
    n = 1
    for name in ("e2b.sandbox_async.sandbox_api", "e2b.sandbox_sync.sandbox_api", "e2b.sandbox_async.paginator",
                 "e2b.sandbox_sync.paginator", "e2b.template_async.build_api", "e2b.template_sync.build_api",
                 "e2b.volume.volume_async", "e2b.volume.volume_sync"):
        try:
            m = sys.modules.get(name) or importlib.import_module(name)
            if getattr(m, "handle_api_exception", None) is orig:
                m.handle_api_exception = wrapped
                n += 1
        except Exception:  # noqa: BLE001
            pass
    return n


def exc_detail(e, limit=1000):
    """异常 → 写进 CSV detail 的文本：str(e) + 补上的原始响应字段（status_code / request_id / body / headers，
    由 _patch_e2b_errors 挂上去的；非 API 异常没有这些字段就只有 str(e)）。"""
    parts = [str(e)]
    sc = getattr(e, "status_code", None)
    rid = getattr(e, "request_id", None)
    body = getattr(e, "body", None)
    hdrs = getattr(e, "headers", None)
    if sc is not None:
        parts.append(f"status_code={sc}")
    if rid:
        parts.append(f"request_id={rid}")
    if body not in (None, ""):
        b = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
        parts.append("body=" + b.strip()[:600])
    if hdrs:
        try:
            parts.append("headers=" + json.dumps(hdrs, ensure_ascii=False))
        except Exception:  # noqa: BLE001
            parts.append(f"headers={hdrs!r}")
    return " | ".join(parts)[:limit]


def main():
    _patch_e2b_errors()
    ap = argparse.ArgumentParser(description="沙箱生命周期管理操作批量计时")
    ap.add_argument("--template", default=os.environ.get(
        "TEMPLATE_ID", "92db8659-f980-4576-80ec-c7cf9b69348f"))
    ap.add_argument("--snapshots", default="",
                    help="快照引用（templateID:buildID），逗号分隔或 @refs.txt；"
                         "给了它就不看 --template；不足台数自动循环复用")
    ap.add_argument("--count", type=int, default=5, help="管理操作阶段的沙箱台数")
    ap.add_argument("--sla", type=float, default=None,
                    help="达标阈值（秒）：volley 拉起报告的达标率 / phase 模式各指标 p90 的考核线；"
                         "默认 2.0（phase 模式 3.0）")
    ap.add_argument("--mode", choices=["serial", "burst", "volley", "load", "phase"], default="serial",
                    help="serial=精准口径(默认,队列深度=1)；burst=独立流水并发对照；"
                         "volley=N 个 sandbox 并发执行同一操作(并发 pause/resume/kill)；"
                         "load=定速加载(开环固定 QPS 持续下发到总台数,每快照一个子进程节拍器)；"
                         "phase=分相串行(每轮 1 镜像×1 QPS×N 台：create→pause→connect→kill 四相串行,"
                         "create/connect 定速、pause/kill 一次一批固定间隔；镜像×QPS 多轮)")
    ap.add_argument("--skip-ttl", action="store_true", help="跳过 TTL 销毁观察")
    ap.add_argument("--skip-ops", action="store_true", help="跳过管理操作，只测 TTL")
    ap.add_argument("--ttl", type=int, default=180, help="TTL 时长（秒，≥60）")
    ap.add_argument("--ttl-count", type=int, default=3, help="TTL 观察沙箱台数")
    ap.add_argument("--poll", type=float, default=2.0, help="TTL 轮询周期（秒）")
    ap.add_argument("--grace", type=float, default=300,
                    help="到期后继续观察上限（秒），超过即报未观察到")
    ap.add_argument("--ops-timeout", type=int, default=None,
                    help="管理操作阶段沙箱的 TTL（秒；默认 3600，load 默认 300 作泄漏兜底；phase 全程约 20~30 分钟/轮，"
                         "默认 3600 够用）")
    ap.add_argument("--ready-timeout", type=float, default=120,
                    help="create_verify/resume_verify 的 echo 重试上限（秒）")
    ap.add_argument("--keep", action="store_true",
                    help="不执行 kill（跳过主动销毁参照）")
    # ── load 专用 ──
    ap.add_argument("--qps", type=int, default=100, help="load：固定的总 QPS（均摊到各快照）")
    ap.add_argument("--total", type=int, default=None,
                    help="总台数，下发完即停（load 默认 500；phase 默认 4000 = 每轮台数）")
    ap.add_argument("--bucket-seconds", type=float, default=1.0,
                    help="load：统计分档时长（秒）；默认 1.0 = 每秒一档（累计 100/200/… 台）")
    ap.add_argument("--pause-retry", type=int, default=0,
                    help="load：pause 被拒（如 429 too many inflight pausing）后的重试次数，间隔 0.5s，"
                         "重试等待计入 pause 耗时；0=单次调用不重试（默认，失败单独计数）")
    ap.add_argument("--skip-pause", action="store_true",
                    help="load：只测 create→echo ok 一条线（每台 create→echo ok→kill），"
                         "跳过 pause→connect→echo ok；用于平台 pause/kill 限流时单测拉起链路")
    ap.add_argument("--kill-retry", type=int, default=6,
                    help="load：kill 被拒（如账号级 429）后的重试次数，0.5s 起指数退避（上限 8s），"
                         "重试等待计入 kill 耗时、不影响 create→echo 读数；0=不重试")
    ap.add_argument("--finalize-load", default=None, metavar="STEM",
                    help="load：父进程中途退出后，用子进程分片 <STEM>.w*.csv/.json 重建合并 CSV/meta/Excel，"
                         "其余 load 参数按原命令传，如 --finalize-load lifecycle_ops_20261125_221211_load")
    # ── phase 专用 ──
    ap.add_argument("--images", default="",
                    help="phase：镜像列表，顺序即轮次顺序。逗号分隔的引用（templateID 或 templateID:snapshotID），"
                         "或 @images.txt（每行 `ref [name=标签] [mount=挂载点] [health=URL] [health_cmd=\"shell\"] "
                         "[init_cmd=\"shell\"] [start_cmd=\"shell\"] [live=URL] [sfs_id=文件系统ID] [sfs_root=共享根] "
                         "[sfs_path=共享路径] [sfs_ro=1] [sfs_cred=1] [storage_json='{...}'] [storage_key=metadata键]`，"
                         "每个镜像可单独配挂载点/就绪探针/应用初始化/启动命令/SFS Turbo 挂载）；不填则用 --snapshots/--template 单镜像")
    ap.add_argument("--phases", default="create,pause,connect,kill",
                    help="phase：本轮跑哪几相，逗号分隔，必须含 create 与 kill（默认四相全跑）。如 --phases create,kill 只测 "
                         "create（含 echo ok/挂载/就绪链）→ kill，pause/connect 整相跳过、不记行（汇总里为 —/0）")
    ap.add_argument("--qps-list", default="10,50,100",
                    help="phase：create/connect 的 QPS 档位，逗号分隔，每个镜像按顺序各跑一轮（默认 10,50,100 → 每镜像 3 轮）")
    ap.add_argument("--batch-size", type=int, default=100, help="phase：pause/kill 一次下发的台数（默认 100）")
    ap.add_argument("--batch-interval", type=float, default=5.0,
                    help="phase：pause/kill 相邻两批的下发间隔（秒）。测试模型写 10s、测试方法写 5s（出现两次），"
                         "脚本默认 5s；100 台/5s ≈ 1200 次/分钟正好压着账号级配额，大量 429 时改 10")
    ap.add_argument("--batch-mode", choices=["open", "closed"], default="open",
                    help="phase：pause/kill 批量下发方式。open=开环，按固定间隔不等上一批返回（默认，对应"
                         "「一次发 100、间隔 N 秒直到全部下发完」）；closed=闭环，上一批全部返回后再等间隔")
    ap.add_argument("--phase-gap", type=float, default=5.0,
                    help="phase：前一相全部完成后到下一相的间隔（秒，默认 5）")
    ap.add_argument("--mount-point", default="",
                    help="phase：挂载探测的挂载点（如 /home/gem 或 /mnt/aio）；轮询沙箱内 /proc/self/mountinfo 首次命中该挂载点"
                         "且挂载选项为 rw 即记「挂载完成」。--images 文件里可按镜像覆盖；不配则挂载阶段记 skipped。"
                         "配了 --sfs-id 时它同时是 create 挂载的 mountDir，必须在 /home /mnt /data /tmp 之下（平台限制）")
    ap.add_argument("--health-url", default="",
                    help="phase：业务就绪探针 URL，沙箱内 curl 取状态码首次 200 即记「业务就绪」。必须是应用就绪口"
                         "（如 http://127.0.0.1:8080/readyz：应用初始化完成后才 200；/healthz 这类存活口一直在 200，不够）。"
                         "配了 --init-cmd 则先执行初始化再轮询。--images 文件里可按镜像覆盖；不配则就绪阶段记 skipped")
    ap.add_argument("--health-cmd", default="",
                    help="phase：自定义业务就绪探针（沙箱内 shell，exit 0 即应用就绪），优先于 --health-url")
    ap.add_argument("--init-cmd", default="",
                    help="phase：应用初始化命令（沙箱内 shell，业务就绪 = 应用就绪：挂载命中后先同步执行一次，再轮询就绪探针）。"
                         "如 anzhu 启动 Codex：curl -s -o /dev/null -m 120 -X POST -H 'Content-Type: application/json' "
                         "-d '{\"env\":{}}' -w '%%{http_code}' http://127.0.0.1:8080/internal/v1/runtime/init。"
                         "耗时计入就绪段（detail 记 init 耗时与结果），须配 --health-url/--health-cmd；"
                         "images.txt 里 init_cmd= 可按镜像覆盖")
    ap.add_argument("--init-on-resume", action="store_true",
                    help="phase：connect 链（pause 后恢复）也重跑 init_cmd；默认不跑（keep_memory 全量内存快照恢复后应用"
                         "状态仍在，只探就绪）；--pause-drop-memory 冷启动时自动重跑")
    ap.add_argument("--start-cmd", default="",
                    help="phase：应用启动命令（沙箱内 shell）——模板本身不带 start_cmd 时，由脚本在 create 后于沙箱内后台拉起"
                         "应用（如 anzhu：cd /data0/www/htdocs/code && export …; exec python3.12 -u -m uvicorn app.main:app "
                         "--host 0.0.0.0 --port 8080），存活探针 --live-url 首次 200 记「应用启动」（含拉起耗时），之后再走 "
                         "init_cmd / 就绪探针；images.txt 里 start_cmd= 可按镜像覆盖。connect 链默认不重跑（见 --start-on-resume）")
    ap.add_argument("--live-url", default="",
                    help="phase：应用存活探针 URL（如 http://127.0.0.1:8080/healthz），只用于 start_cmd 之后判应用进程已起；"
                         "配了 --start-cmd 必须配（就绪探针在 init 前一直 503，不能当存活口）；images.txt 里 live= 可按镜像覆盖")
    ap.add_argument("--pyserver-probe", action="store_true",
                    help="phase：aio 镜像——echo ok 后单独轮询 8091 python-server 的 /health 首次 200（CSV 记 pyserver_health 段），"
                         "就绪后在沙箱内读它的进程启动时刻（/proc/<pid>/stat，沙箱时钟；CSV 记 pyserver_start），再记"
                         "pyserver_ready（进程启动 → /health 首次 200）；Excel 逐台明细多三列")
    ap.add_argument("--app-probe", action="store_true",
                    help="phase：aio 镜像——echo ok 后在沙箱内起 watcher（0.1s），记每个业务进程（python-server/nginx/nodejs-repl/"
                         "mcp-server-browser/code-server/jupyter/chrome-cdp + Xvnc/websocat/桌面类…）首次就绪时刻，业务就绪后读回，"
                         "CSV 每个应用一行 app_<name>（issue=create 下发，ret=该应用首次就绪）；Excel 多「各应用就绪」sheet")
    ap.add_argument("--start-on-resume", action="store_true",
                    help="phase：connect 链（pause 后恢复）也重跑 start_cmd；默认不跑（keep_memory 内存快照恢复后应用进程还在）；"
                         "--pause-drop-memory 冷启动时自动重跑")
    # ── phase：create 时注入沙箱级持久化存储挂载（官方 SDK 文档「存储管理」，metadata 方式）──
    ap.add_argument("--sfs-id", default="",
                    help="phase：create 时挂载的 SFS Turbo 文件系统 ID（sfsTurboId，UUID），所有镜像共用；给 @文件 则读其首个非空行"
                         "（如 @../turbo-id.txt，UUID 不抄进命令行）；images.txt 里 sfs_id= 可按镜像覆盖（同样支持 @文件）。"
                         "配了它 create 就带 metadata 挂载（mountDir = 该镜像挂载点），不配则 create 不带存储 metadata。"
                         "前提：模板出站网络为 VPC 模式；挂载点须在 /home /mnt /data /tmp 之下（平台限制）")
    ap.add_argument("--sfs-root", default="/", help="phase：SFS Turbo 共享根 shareRoot（须以 / 开头，默认 /）")
    ap.add_argument("--sfs-path", default="", help="phase：SFS Turbo 共享路径 sharePath（共享根下的子路径，须以 / 开头，默认空=不传）；"
                                                   "可带占位符 {idx}（台序号 1 起）/ {idx0}（0 起），每台 create 带自己的子路径，"
                                                   "如 /beike_anzhu/test{idx} → 第 1 台 /beike_anzhu/test1（images.txt sfs_path= 同样支持）")
    ap.add_argument("--sfs-ro", action="store_true", help="phase：SFS Turbo 只读挂载（readOnly=true）")
    ap.add_argument("--sfs-cred", action="store_true",
                    help="phase：注入会话临时凭证访问该文件系统（withSessionCredential=true）")
    ap.add_argument("--storage-key", default=STORAGE_KEY_DEFAULT,
                    help="phase：沙箱级存储挂载所在的 metadata 键（默认 agentsandbox.storage.sfs，2026-11-28 平台实测确认；"
                         "OBS 对应 agentsandbox.storage.obs；images.txt storage_key= 可按镜像覆盖）")
    ap.add_argument("--probe-interval", type=float, default=0.2,
                    help="phase：echo/挂载/就绪探针的轮询间隔（秒，默认 0.2）；阶段时延分辨率 ≤ 1 个间隔 + 命令耗时")
    ap.add_argument("--pause-drop-memory", action="store_true",
                    help="phase：pause 时 keep_memory=False（只保留文件系统，恢复时冷启动）；默认全量内存快照")
    ap.add_argument("--excel-final-only", action="store_true",
                    help="phase：不在每轮结束后重建 Excel，只在全部跑完后生成一次（逐台明细 2 万多行时省时间）")
    args = ap.parse_args()

    if args.ops_timeout is None:
        args.ops_timeout = 300 if args.mode == "load" else 3600
    if args.sla is None:
        args.sla = 3.0 if args.mode == "phase" else 2.0
    if args.total is None:
        args.total = 4000 if args.mode == "phase" else 500
    if args.mode == "load":
        # 开环加载只看时延，不做 TTL 观察；每台末尾 kill，TTL 只是泄漏兜底
        args.skip_ttl = True
        args.skip_pause = False
        if args.skip_ops:
            raise SystemExit("load 模式不支持 --skip-ops")
        if args.qps < 1 or args.total < 1:
            raise SystemExit("--qps/--total 必须 ≥1")
        if args.bucket_seconds <= 0 or args.pause_retry < 0 or args.kill_retry < 0:
            raise SystemExit("--bucket-seconds 必须 >0，--pause-retry / --kill-retry 必须 ≥0")
    elif args.mode == "phase":
        # 分相串行同样不做 TTL 观察；每台末尾 kill，TTL 只是泄漏兜底
        args.skip_ttl = True
        args.skip_pause = False
        if args.skip_ops:
            raise SystemExit("phase 模式不支持 --skip-ops")
        try:
            args.qps_list = [int(x) for x in args.qps_list.split(",") if x.strip()]
        except ValueError:
            raise SystemExit("--qps-list 必须是逗号分隔的整数，如 10,50,100")
        if not args.qps_list or min(args.qps_list) < 1:
            raise SystemExit("--qps-list 必须 ≥1")
        if args.total < 1 or args.batch_size < 1:
            raise SystemExit("--total / --batch-size 必须 ≥1")
        if args.batch_interval <= 0 or args.phase_gap < 0 or args.probe_interval <= 0:
            raise SystemExit("--batch-interval / --probe-interval 必须 >0，--phase-gap 必须 ≥0")
        if args.pause_retry < 0 or args.kill_retry < 0:
            raise SystemExit("--pause-retry / --kill-retry 必须 ≥0")
        if args.finalize_load:
            raise SystemExit("--finalize-load 只用于 --mode load")
    else:
        args.skip_pause = False
        if args.finalize_load:
            raise SystemExit("--finalize-load 只用于 --mode load")

    if not os.environ.get("E2B_API_KEY"):
        raise SystemExit("缺少 E2B_API_KEY 环境变量。"
                         "PowerShell:  $env:E2B_API_KEY='<你的key>'；"
                         "永久:  setx E2B_API_KEY <key>（重开终端生效）")

    if args.finalize_load:
        # 父进程没跑完的分片重建：汇总行追加到原 TXT，Excel 照常生成
        stem = args.finalize_load
        rep = Report(stem + ".txt")
        rep._txt.close()
        rep._txt = open(stem + ".txt", "a", encoding="utf-8")
        try:
            csv_path, meta_path = finalize_load(args, stem, rep)
        finally:
            rep.close()
            _load_excel_say(csv_path)
        return

    display_n = args.ttl_count if args.skip_ops else args.count
    refs_ops, n_src = load_refs(args.snapshots, max(display_n, 1), args.template)
    meta_path = None
    if args.mode == "phase":
        # phase 不按 --count 取台数：每轮 --total 台，镜像列表决定轮次
        images = parse_images(args.images, refs_ops[0], args.mount_point, args.health_url, args.health_cmd,
                              {"id": args.sfs_id, "root": args.sfs_root, "path": args.sfs_path,
                               "ro": args.sfs_ro, "cred": args.sfs_cred}, args.storage_key, args.init_cmd,
                              args.start_cmd, args.live_url)
        for im in images:                           # 存储挂载配错（有 sfs_id 没挂载点 / storage_json 非 JSON）在起跑前就报
            storage_metadata(im)
            if im.get("init_cmd") and not (im["health_cmd"] or im["health"]):
                raise SystemExit(f"镜像 {im['name']} 配了 init_cmd 但没有就绪探针（health= 或 health_cmd=）："
                                 "业务就绪以探针首次命中为准，init_cmd 只是它之前的应用初始化")
            if im.get("start_cmd") and not im.get("live"):
                raise SystemExit(f"镜像 {im['name']} 配了 start_cmd 但没有存活探针（live=）："
                                 "脚本后台拉起应用后要靠存活口（如 /healthz）判「应用启动」，就绪口在 init 前一直 503 不能用")
        src_desc = "、".join(f"{im['name']}（{im['ref']}）" for im in images)
        meta_path = os.path.join(BASE, f"lifecycle_ops_{TS}_{args.mode}.meta.json")
    elif args.mode == "load":
        # load 不按 --count 取台数：每个快照各起一个子进程，台数由 --total 决定
        refs_ops, n_src = load_refs(args.snapshots, n_src, args.template)
        display_n = n_src
        src_desc = (f"快照引用 x{n_src}（定速加载，每快照独立节拍器）" if args.snapshots
                    else f"模板 {args.template}（定速加载，单节拍器）")
    else:
        src_desc = (f"快照引用 x{n_src}（循环复用至 {display_n} 台）" if args.snapshots
                    else f"模板 {args.template}")

    rep = Report(os.path.join(BASE, f"lifecycle_ops_{TS}_{args.mode}.txt"))
    csv_path = os.path.join(BASE, f"lifecycle_ops_{TS}_{args.mode}.csv")
    all_rows = []
    t0 = time.monotonic()
    rep.emit("═" * 64)
    rep.emit(f" 生命周期管理操作计时  来源: {src_desc}")
    if args.mode == "load":
        rep.emit(f" {time.strftime('%Y-%m-%d %H:%M:%S')}  定速加载 总 {args.qps} QPS → "
                 f"{args.total} 台（每 {args.bucket_seconds:g}s 一档）"
                 f"  沙箱 TTL {args.ops_timeout}s（泄漏兜底）"
                 + ("  只测 create→echo ok（--skip-pause）" if args.skip_pause else ""))
    elif args.mode == "phase":
        rep.emit(f" {time.strftime('%Y-%m-%d %H:%M:%S')}  分相串行 {len(images)} 镜像 × QPS {args.qps_list} → "
                 f"{len(images) * len(args.qps_list)} 轮 × {args.total} 台  "
                 f"pause/kill 一次 {args.batch_size} 台、间隔 {args.batch_interval:g}s  "
                 f"沙箱 TTL {args.ops_timeout}s（泄漏兜底）  SLA p90<{args.sla:g}s")
    else:
        rep.emit(f" {time.strftime('%Y-%m-%d %H:%M:%S')}  操作台数 {args.count}  "
                 f"TTL 台数 {args.ttl_count}  模式 {args.mode}  "
                 f"TTL={'关' if args.skip_ttl else f'{args.ttl:.0f}s'}")
    rep.emit("═" * 64)
    try:
        if args.mode == "load":
            all_rows.extend(run_load(args, refs_ops, rep, csv_path))
        elif args.mode == "phase":
            run_phase(args, images, rep, csv_path, meta_path)
        elif not args.skip_ops:
            if args.mode == "serial":
                for i in range(args.count):
                    all_rows.extend(run_ops_one(i, refs_ops[i], args, rep))
            elif args.mode == "volley":
                rep.emit(f"[{time.strftime('%H:%M:%S')}] === {args.count} 个 sandbox 并发生命周期操作 ===")
                all_rows.extend(run_volley(args, refs_ops, rep))
            else:
                rep.emit(f"[{time.strftime('%H:%M:%S')}] === {args.count} 个 sandbox 并发生命周期操作（独立流水） ===")
                gun = threading.Barrier(args.count + 1)
                lock = threading.Lock()

                def worker(i):
                    try:
                        gun.wait(timeout=120)
                    except threading.BrokenBarrierError:
                        rep.emit(f"[{i + 1}] 发令前掉线，跳过")
                        return
                    rows = run_ops_one(i, refs_ops[i], args, rep)
                    with lock:
                        all_rows.extend(rows)

                from concurrent.futures import ThreadPoolExecutor
                with ThreadPoolExecutor(max_workers=args.count) as pool:
                    futs = [pool.submit(worker, i) for i in range(args.count)]
                    gun.wait(timeout=120)
                    for f in futs:
                        f.result()

            if args.mode == "volley":
                rep.emit(f"\n管理操作耗时统计（并发口径：{args.count} 个 sandbox "
                         f"同一瞬间执行同一操作，队列深度={args.count}）────────")
            else:
                rep.emit("\n──────── 管理操作耗时统计 ────────")
            print_op_stats(all_rows, rep)

        if not args.skip_ttl:
            refs_ttl, _ = load_refs(args.snapshots, args.ttl_count, args.template)
            run_ttl(args, refs_ttl, rep, all_rows)

        rep.emit(f"\n 总墙钟 {time.monotonic() - t0:.0f}s")
        rep.emit(f" 报告 -> {rep.txt_path}")
        rep.emit(f" CSV  -> {csv_path}")
    finally:
        if args.mode not in ("load", "phase"):
            save_csv(all_rows, csv_path)
        rep.close()
        # 固化产出：跑完自动刷新双 sheet Excel（Sheet1 场景对比 / Sheet2 逐台明细）
        try:
            base_dir = os.path.dirname(os.path.abspath(__file__))
            sys.path.insert(0, base_dir)
            if args.mode == "load":
                _load_excel_say(csv_path)
            elif args.mode == "phase":
                _phase_excel_say(csv_path, meta_path)
            else:
                import make_excel
                xlsx_path, rows_n = make_excel.build(base_dir)
                _say(f" XLSX -> {xlsx_path}  (逐台 {rows_n} 行)")
        except Exception as e:
            _say(f" XLSX 生成失败（CSV/TXT 已落盘不受影响）: {type(e).__name__}: {str(e)[:100]}")


def _say(msg):
    """屏幕输出；stdout 可能是已断开的 SSH 管道，写失败不能影响已落盘的结果。"""
    try:
        print(msg, flush=True)
    except OSError:
        pass


def _load_excel_say(csv_path):
    """load 的 Excel 是独立的定速报告（定速汇总/分快照/逐台明细/下发节奏/口径说明），
    不混入 make_excel 的场景对比；数据源 = 合并 CSV + 同名 .meta.json。"""
    import load_excel
    xlsx_path, n_detail = load_excel.build(csv_path, csv_path[:-4] + ".meta.json")
    _say(f" XLSX -> {xlsx_path}  (逐台 {n_detail} 行)")
    return xlsx_path


def _phase_excel_say(csv_path, meta_path):
    """phase 的 Excel 是独立的分相串行报告（汇总/分轮明细/逐台明细/批量节奏/下发节奏/口径说明），
    不混入 make_excel 的场景对比；数据源 = CSV + 同名 .meta.json（6 轮汇总表已在 TXT 报告末尾）。"""
    import phase_excel
    xlsx_path, n_detail = phase_excel.build(csv_path, meta_path)
    _say(f" XLSX -> {xlsx_path}  (逐台 {n_detail} 行)")
    return xlsx_path


if __name__ == "__main__":
    main()
