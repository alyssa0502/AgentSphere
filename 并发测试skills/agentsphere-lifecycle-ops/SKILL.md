---
name: agentsphere-lifecycle-ops
description: AgentSphere 沙箱生命周期管理操作计时（含并发生命周期压测）。四种模式：serial 精准统计 pause、resume(connect)、create_verify（echo 探针，create→可用）、restart（平台无接口则标注）、update_timeout（set_timeout 更新 TTL，覆盖 updated 事件）、kill 的纯执行耗时；volley 并发模式（N 个 sandbox 先全部到位，然后同一瞬间全员执行同一操作——50 个 sandbox 并发 pause / 并发 resume / 并发 kill）= "n 个快照同时执行生命周期管理"的严格口径；burst 独立流水并发对照；load 定速加载（开环固定速率：多快照总 100 QPS（4 快照各 25）持续下发到累计 500 台，每秒一档，每快照一个子进程节拍器，按档记 create→echo ok / pause→connect→echo ok 的 p50/p90/p99 + 全量合计，出独立 Excel）；phase 分相串行（镜像 × create/connect 的 QPS 档位多轮：每轮 N 台按 create（定速）→pause（一次 100 台固定间隔）→connect（定速）→kill 四相串行，每台逐段打印 create / echo ok / 挂载 / 业务就绪 / pause / connect / kill 的下发与返回时刻，输出各段及 create→挂载完成 / create→业务就绪 的 P50/P90/P99/P100 与成功率，考核 100 QPS 轮 p90<3s，出独立 Excel）。另含 TTL 到期自动销毁的回收延迟观察（双确认轮询，实测平台批量清扫 +60s）。当用户要测沙箱暂停/恢复/重连/命令执行/销毁耗时、并发生命周期管理、固定 QPS 持续加载到 N 台、镜像拉起到挂载/业务可用的逐段时延（分相串行 + pause/kill 批量定速下发）、TTL 回收速度、管理面操作延迟分位数时使用此技能。
---

# AgentSphere 生命周期管理操作计时（串行精准 / 并发 / 定速加载 / 分相串行 / TTL 观察）

## 客户场景

- **管理面延迟**：用户点"暂停/恢复"后多久生效（pause / resume 单操作耗时分布）
- **并发生命周期管理**：N 个用户同时暂停/恢复/销毁各自的沙箱，管理面承压与单台耗时变化（volley 模式）
- **镜像拉起到业务可用**：create/connect → echo ok → 挂载点就绪 → 应用启动（模板不带启动命令时由脚本 `start_cmd` 后台拉起）→ 应用初始化（如 Codex 启动）→ 应用就绪（`/readyz` 200）的逐段时延，按镜像 × QPS 档位分轮（phase 模式）；pause/kill 一次 100 台、固定间隔批量下发的时延分布与成功率
- **TTL 回收合规**：到期后平台多久真正回收资源（计费/配额视角的"到点即停"验证）
- **长会话保活成本**：resume(connect) 的恢复速度决定"暂停挂起→继续使用"的体验
- **销毁速度**：kill 的主动回收延迟（也是所有压测的清理成本参照）

## 环境准备

```powershell
$py = "C:\Users\Administrator\agentsphere-demo\venv\Scripts\python.exe"

# 三件套（key 不落盘；换区域整体换）
$env:E2B_API_URL    = "https://agentsandbox.cn-southwest-2.myhuaweicloud.com"
$env:E2B_SANDBOX_URL = "https://default-sandbox-gateway-mq4gcnrxgj.agentgateway.cn-southwest-2.huaweicloud-agentnetwork.com"
$env:E2B_API_KEY    = "<你的key>"     # setx E2B_API_KEY <key> 可永久
```

## 快速开始

```powershell
# 冒烟：1 台管理操作 + 1 台 TTL/90s（约 4 分钟出全量结果）
& $py lifecycle_ops_bench.py --count 1 --ttl-count 1 --ttl 90

# 标准测试：串行 5 台 + TTL 3 台/180s
& $py lifecycle_ops_bench.py

# ★ 并发生命周期操作：N 个 sandbox 先全部 create 到位，
#   然后同一瞬间全员执行同一操作（并发 pause / 并发 resume / 并发 kill）
& $py lifecycle_ops_bench.py --mode volley --count 20 --skip-ttl

# 独立流水并发对照（N 台各跑各的完整链路，相位错开）
& $py lifecycle_ops_bench.py --mode burst --count 20

# 只测管理操作 / 只测 TTL
& $py lifecycle_ops_bench.py --skip-ttl
& $py lifecycle_ops_bench.py --skip-ops --ttl 120 --ttl-count 5

# ★ 场景一（实测定版）：1 个快照引用拉 50 台，并发生命周期操作
#   （N 个 sandbox 先全部 create 到位，然后同一瞬间并发 pause / 并发 resume / 并发 kill）
& $py lifecycle_ops_bench.py --snapshots "<模板ID>:<快照ID>" --count 50 --mode volley --skip-ttl

# ★ 场景二（实测定版）：N 个快照各拉 1 台，并发生命周期操作
#   （引用文件 = burst-create skill 的 snapshot_probe.py 产出；PowerShell 里 @文件 必须带引号）
& $py lifecycle_ops_bench.py --snapshots "@snapshots_found.txt" --count 50 --mode volley --skip-ttl

# ★ 定速加载：4 快照总 100 QPS（每快照 25），持续下发到累计 500 台（每秒 +100 台）
#   每台独立跑 create→echo ok→pause→connect→echo ok→kill，按秒分档记 p50/p90/p99 + 合计 → 独立 Excel
& $py lifecycle_ops_bench.py --snapshots "@snapshots.txt" --mode load

# 改 QPS / 总台数；先小规模冒烟再上量
& $py lifecycle_ops_bench.py --snapshots "@snapshots.txt" --mode load --qps 200 --total 1000
& $py lifecycle_ops_bench.py --snapshots "@snapshots.txt" --mode load --qps 20 --total 40

# ★ 分相串行（镜像 × QPS 多轮）：2 镜像 × 10/50/100 QPS → 6 轮，每轮 4000 台
#   每轮 create(定速)→pause(一次 100 台/间隔 5s)→connect(定速)→kill(一次 100 台/间隔 5s) 四相串行，
#   每台打印 create/echo ok/挂载/业务就绪/pause/connect/kill 的下发→返回时刻；考核 100 QPS 轮 p90<3s
& $py lifecycle_ops_bench.py --mode phase --images "@images.txt"

# 分相串行冒烟：2 镜像 × 10 QPS × 30 台，pause/kill 一次 10 台（1~2 分钟）
& $py lifecycle_ops_bench.py --mode phase --images "@images.txt" --total 30 --qps-list 10 --batch-size 10
```

每轮跑完**自动产出 Excel**（`生命周期场景对比.xlsx`，Sheet1=场景一/场景二对比+场景说明+存在问题，Sheet2=逐台 sandbox 明细），默认与 CSV 同目录；设环境变量 `LIFECYCLE_EXCEL_OUT`（如 `setx LIFECYCLE_EXCEL_OUT "C:\Users\<你>\Desktop"`）可重定向落盘位置。数据源自动发现：扫描目录里 `lifecycle_ops_*.csv`，按文件名后缀（无后缀旧文件按内容判别）取各「模式×场景」最新一轮，无需手工指定文件名。**load / phase 模式的 Excel 是各自独立的文件**（与 CSV 同名的 `.xlsx`，由 `load_excel.py` / `phase_excel.py` 生成），不进 `生命周期场景对比.xlsx`（`make_excel.py` 自动跳过 `_load` / `_phase` 文件）。

## volley vs burst：机制差异与着重测试点

### 下发执行机制（怎么跑的）

**volley（同相齐发）——每相一发令枪，全场硬对齐：**

```text
create 相:   N 台同时下发 create（barrier 发令枪）→ 各台陆续返回
             ⛔ 全场屏障：等最慢一台 create 返回
verify 相:   发令枪 → N 台同一瞬间下发 echo
pause 相:    发令枪 → N 台同一瞬间下发 pause
             ⛔（此后 resume / resume_verify / kill 每相都硬对齐）
```

- 代码实现：每个操作相一个 `threading.Barrier(N+1)`，上一相全员返回才放行下一相
- 任何一台慢，全场陪等——等待如实计入每台读数（每台锚点=该台自己前一相的返回时刻）
- 测的是"队列深度=N"的最恶劣口径

**burst（独立流水）——每台各跑各的完整链路：**

```text
台1: create → verify → pause → resume → verify → kill   （一条龙跑完）
台2:   create → verify → pause → … → kill               （相位自然错开）
台N:     create → …                                      （互不等）
```

- 每台独立执行完整链路，无任何屏障；N 路流水同时进行、相位错开
- 墙钟含平台排队，读数 = 该台链路各操作在"真实混合负载"下的耗时

### 着重测试点

| | volley | burst |
|---|---|---|
| 测什么 | 并发度=N 时单操作耗时分布（管理面瞬时 N 路承压） | N 个用户各自独立操作的混合负载与吞吐 |
| 口径性质 | 最恶劣（人为全场对齐） | 自然（相位错开，无人工等待） |
| 读数含 | 等最慢台 + 被平台 hold + 重试 | 平台自然排队 + 被平台 hold + 重试 |
| 分量分解 | volley − serial ≈ 对齐等待+hold 分量 | burst − serial ≈ 平台自然排队分量 |
| 典型问题 | "50 个用户同一瞬间全点暂停，单台多慢" | "50 个用户各自操作，总吞吐/墙钟多少" |

### 两者必须对照跑（11-23 实测，bb468965，各 50 台）

| 读数 p50 | 场景一 volley | 场景一 burst | 场景二 volley | 场景二 burst |
|---|--:|--:|--:|--:|
| create_verify | 2.49s | 2.82s | 0.43s | 0.44s |
| resume_verify | 4.73s | **8.69s**（max 18.7） | 0.93s | **0.36s** |
| 总墙钟 | 22s | 22s | 6s | 5s |

- **同快照：burst 反而更长**——流水持续占满同源还原通道，证明"楼梯"是平台还原带宽固有的串行，不是 volley 对齐的测法 artifact
- **异快照：burst 更顺**——相位错开无瞬时还原争抢
- 结论只有对照才拿得到：单独任一模式的读数都分不清"等待"来自测法还是平台

### 输出标识

- **XLSX（每轮自动刷新）**：`生命周期场景对比.xlsx`——Sheet1「场景对比」= 场景一/场景二 × volley/burst 各组 p50/p90/max + 失败数 + 场景说明 + 存在问题；Sheet2「逐台明细」= 全量 sandbox_id/模板/快照引用/各操作耗时/状态
- CSV/TXT 文件名自带模式：`lifecycle_ops_<时间戳>_<serial|volley|burst>.csv/.txt`；txt 报告头有 `模式` 字段；CSV 结构可判（volley 按操作分段、50 行一相、off≈0；burst 单台链路交错、off 单调递增）
- 只想重建 Excel 不跑压测：`python make_excel.py [--base CSV目录] [--out 路径]`（数据源自动发现，取各组合最新一轮）

## load（定速加载）：固定 QPS 持续下发到总台数

**测什么**：固定到达速率下（如 4 快照总 100 QPS、每快照 25），从第 1 台到第 500 台，`create→echo ok` 与 `pause→connect→echo ok` 的时延分位数怎么随在途台数累积而变化、有没有失败——"n 个快照以固定 QPS 持续拉起沙箱"的口径。

```text
总 QPS     100 ──── 100 ──── 100 ──── 100 ──── 100      ← 固定不变（--qps）
每快照      25 │     25 │     25 │     25 │     25 │     ← 4 快照均摊（不整除时前几个各 +1）
t+        0~1s  │  1~2s  │  2~3s  │  3~4s  │  4~5s  │     ← 每 1s 一档（--bucket-seconds）
累计台数   100   │   200  │   300  │   400  │   500   │    ← --total 500，下发完即停
每档台数   100   │   100  │   100  │   100  │   100   │
```

- **开环**：不论上一台是否完成，节拍器按固定速率等间隔下发 create——"每秒增长 100" 指到达速率 100 QPS，不是并发数；在途台数 ≈ QPS × 单台耗时（单台约 2~6s → 峰值几百台）
- **每快照一个子进程**（`multiprocessing` spawn）+ 各自 asyncio 事件循环 + 节拍器：绕开 GIL，保证每快照 QPS 精确；父进程只对齐 T0、心跳、合并分片、清扫泄漏
- **每台归属的档 = create 发出时所处的时段**（第 k 档 ≈ 累计第 (k−1)×100+1 ~ k×100 台）；另有全量「合计」列
- **发令器自检**：每个子进程采样事件循环延迟；p99 > 50ms 会打 ⚠，说明压测机自己跟不上节拍、读数含客户端排队（先排除这个再下平台结论）
- **沙箱 TTL 300s 作泄漏兜底**（`--ops-timeout`），每台末尾 kill，异常中断的台由子进程收尾清扫 + 父进程补杀；load 模式自动跳过 TTL 观察

**产出**（文件名 `lifecycle_ops_<时间戳>_load.*`）：
- `.xlsx`（`load_excel.py` 生成，5 个 sheet）：**定速汇总**（一、时延汇总：create→echo ok / pause→connect→echo ok 两行端到端 + 各段拆解，每档 + 合计的 n/p50/p90/p99；二、台数与成功率：计划/下发/各段成功数/成功率/实际 QPS/发令延迟；失败合计；分档说明）、**分快照**（每快照×每档一行 + 每快照合计）、**逐台明细**（sandbox_id/计划与实际下发时刻/各段耗时/结果/备注）、**下发节奏**（按秒：计划 QPS vs 实际下发 / 完成销毁 / 在途台数）、**口径说明**
- `.csv` 长表：`phase,idx,wid,seq,sid,op,elapsed,status,off,detail,level,qps,ref,snap,sched_ts,issue_ts,late_ms`（op = create/create_verify/pause/resume/resume_verify/kill；`level` = 档号，`late_ms` = 发令延迟）
- `.meta.json`：分档表 / 命令 / 子进程状态（发令器延迟、泄漏）/ T0
- `.txt` 控制台报告（含分档汇总表）；`logs/load_<ts>_w<N>.log` 每子进程日志
- 只想重建 Excel：`python load_excel.py --csv <lifecycle_ops_*_load.csv> --out <报告.xlsx>`（有同名 .meta.json 会自动带上分档表）
- 多轮合并看"各档全部请求"的两条端到端时延（create→echo ok / pause→connect→echo ok，n/min/p50/p90/p99/max/均值 + 逐请求明细 + 各档升序全量）：`python e2e_all_requests.py --run <轮1>.csv --run <轮2>.csv … --out <汇总.xlsx>`，控制台同时打一份 Markdown 表；`--skip-pause` 轮次的 pause 线自动标「未测」。其中「整体时间线」sheet 回答"第一批 create 什么时候发、最后一条 echo ok 什么时候回、整批端到端多久"：首个 create 下发时刻 = min(issue_ts)，末个 echo ok 返回 = max(issue_ts + create + create_verify)，整体端到端 = 两者之差（= 下发跨度 + 末台自身 e2e），附 50/90/99% 完成时刻

**上量前先冒烟**：`--qps 20 --total 40`（2 档 40 台）验证链路与产出；默认参数一轮 500 台、5s 下发完 + 收尾。

## phase（分相串行）：镜像 × QPS 多轮，每轮 create→pause→connect→kill

**测什么**：按测试模型"2 个镜像 × create/connect 的 3 个 QPS 档位（10/50/100）= 6 轮，每轮 4000 台；QPS 档位只作用于 create 和 connect，pause/kill 固定一次 100 台、间隔 N 秒；四相串行，前一相全部完成后间隔 5s 再进下一相"——回答每个镜像在各 QPS 下 **create→echo ok→挂载完成→[应用启动]→应用初始化→业务就绪**、**connect→同几步**、**pause**、**kill** 的 P50/P90/P99/P100 与成功率，并**逐台打印 7 个阶段的下发/返回时刻**。**业务就绪 = 应用就绪**（如 Codex 已启动、`/readyz` 才 200），不是 HTTP 存活口的 200。**模板本身不带启动命令时**，配 `start_cmd=`（+ 存活探针 `live=`）由脚本在沙箱内后台拉起应用，多出一段「应用启动」（坑 20）。

```text
轮次 = 镜像 × QPS 档位（顺序：镜像 A 的 10→50→100，再镜像 B 的 10→50→100），每轮同一批沙箱走四相：

  相 1 create            相 2 pause              相 3 connect           相 4 kill
  开环定速 QPS           一次 100 台 / 5s        开环定速 QPS           一次 100 台 / 5s
  第 i 台 T0+i/QPS 下发   开环不等上一批返回      同相 1                 同相 2
  每台链：               40 批 = 4000 台          每台链：               40 批 + 轮末补杀
  create→echo ok→挂载→[启动]→初始化→就绪    connect→echo ok→挂载→[启动]→就绪
  全部台链结束 ──5s──►   全部批返回 ──5s──►      全部台链结束 ──5s──►   全部批返回
```

| 相 | 节奏 | 每台链 | 结束条件 |
|---|---|---|---|
| 1 create | **开环定速**：第 i 台在 T0+i/QPS 下发（T0 = 开相后 3s），不等上一台 | create → echo ok → 挂载探测 → [应用启动] → 应用初始化 → 业务就绪 | 全部台的链结束（在途清零） |
| 间隔 `--phase-gap`（默认 5s） | | | |
| 2 pause | **固定节奏**：一次 `--batch-size`（100）台、每 `--batch-interval`（5s）一批，开环不等上一批返回（`--batch-mode closed` 改闭环） | pause（`--pause-retry` 默认 0，不重试） | 全部批返回 |
| 间隔 5s | | | |
| 3 connect | **开环定速**（同相 1） | connect → echo ok → 挂载探测 → 业务就绪（内存快照恢复，应用进程与状态都在，默认不重新启动/初始化） | 全部台的链结束 |
| 间隔 5s | | | |
| 4 kill | **固定节奏**（同相 2） | kill（被拒按 `--kill-retry` 退避重试，默认 6 次） | 全部批返回 + 轮末补杀失败台（8 并发 × 3 次） |

**每台 7 个阶段的计时点**（对应测试要求"三、单个 sandbox 各个阶段时间"；每段 issue = 调用前最后一个打点、ret = 成功返回第一个打点）：

| 阶段 | 下发（issue） | 返回（ret） | 口径 |
|---|---|---|---|
| (1) create | 调 `AsyncSandbox.create` 前 | 拿到 sandbox_id | 单次调用 |
| (2) echo ok | create 返回后**立即**下发（中间无 await） | 首次 `echo ok` 返回 ok | 失败按 `--probe-interval` 重试到 `--ready-timeout`，读数含重试；detail `attemptN` |
| (3) 挂载 | echo ok 返回 | 轮询 `cat /proc/self/mountinfo` 首次命中挂载点且挂载选项含 `rw` | 分辨率 ≤ 1 个 `--probe-interval`（默认 0.2s）+ 一条命令耗时；detail `pollN` = 第 N 次命中 |
| (3+) 应用启动（可选） | 挂载命中后下发拉起命令前（模板不带启动命令、配了 `start_cmd` 时才有） | 脚本把 `start_cmd` 写成 `/tmp/.lifecycle_start.sh`，`setsid nohup bash` 后台拉起；沙箱内 `curl -m 3 <live_url>` 首次 200 | detail `spawn 0.028s poll19`（拉起命令耗时 + 第 N 次轮询命中）；启动失败的台就绪段记 `skipped(应用未启动)`；恢复链默认 `skipped(内存快照恢复应用仍在)` |
| (4) 业务就绪 | 挂载命中（未配挂载点则 echo ok 返回） | 镜像配了 `init_cmd` 则**先同步执行应用初始化**（如 `POST /internal/v1/runtime/init` 启动 Codex，耗时计入本段），再沙箱内 `curl -m 3 <health_url>` 首次返回 200（或 `health_cmd` exit 0）——探针必须是**应用就绪口**（如 `/readyz`），`/healthz` 这种存活口不行 | 同上；detail `init 14.512s 200`（初始化耗时 + 退出码/末行输出）+ `pollN` |
| (5) pause | 该台所在批的计划时刻 | pause 成功响应 | `--pause-retry` 的 0.5s 等待计入 |
| (6) connect | 定速计划时刻 | connect 返回（拿到会话句柄；paused 沙箱此调用即恢复） | 单次调用；pause 未成功的台记 `skipped(pause未成功)` |
| (7) kill | 该台所在批的计划时刻 | kill 成功响应 | 含 `--kill-retry` 退避等待；`not_found`（台已不存在）也记 ok |

派生指标：**create→挂载完成** = 挂载.ret − create.issue，**create→业务就绪** = 就绪.ret − create.issue（含应用初始化）；connect 同理。只有两端都 ok 才计入。

**逐台打印**（TXT 报告与控制台同步，每台 4 行；skipped 段只标原因、无时刻）：

```text
[R3 imgA qps100 #00042] 7f3a91c2- create 14:02:11.383→14:02:11.464 0.081s | echo ok 14:02:11.464→14:02:11.484 0.020s | 挂载 14:02:11.484→14:02:12.185 0.701s(poll5) | 启动 skipped(未配置启动命令) | 就绪 14:02:12.185→14:02:26.697 14.512s(init 14.512s 200) | create→挂载完成 0.802s  create→业务就绪 15.314s
[R1 anzhu qps10 #00000] f06c00c3 create 22:06:26.817→22:06:27.075 0.258s | echo ok 22:06:27.075→22:06:27.239 0.165s | 挂载 skipped(未配置挂载点) | 启动 22:06:27.239→22:06:31.703 4.463s(spawn 0.028s poll19) | 就绪 22:06:31.703→22:06:43.475 11.772s(init 11.748s 200) | create→挂载完成 —  create→业务就绪 16.658s   ← 模板不带启动命令、不挂载，脚本手动拉起（11-28 实测）
[R3 imgA qps100 #00042] 7f3a91c2- pause(批1) pause 14:09:30.012→14:09:30.258 0.246s
[R3 imgA qps100 #00042] 7f3a91c2- connect 14:09:36.622→14:09:36.988 0.367s | echo ok 14:09:36.988→14:09:37.009 0.021s | 挂载 14:09:37.009→14:09:37.580 0.571s(poll4) | 就绪 14:09:37.580→14:09:37.951 0.371s(poll3) | connect→挂载完成 0.958s  connect→业务就绪 1.329s
[R3 imgA qps100 #00042] 7f3a91c2- kill(批1) kill 14:09:58.709→14:09:58.775 0.065s
```

**镜像列表 `images.txt`**（`--images "@images.txt"`，PowerShell 里 @文件 必须带引号；每行一个镜像，**顺序即轮次顺序**，每个镜像可单独配挂载点/就绪探针/应用初始化/启动命令/create 时的 SFS Turbo 挂载；skill 目录里有 `images.txt.example` 模板）：

```text
# 引用（模板ID 或 模板ID:快照ID）  [name=标签] [mount=挂载点] [health=应用就绪探针URL，200 即业务就绪] [health_cmd="沙箱内 shell，exit 0 即就绪"]
#                                [init_cmd="应用初始化命令：就绪探针前同步执行一次（如 POST /internal/v1/runtime/init 启动 Codex）"]
#                                [start_cmd="应用启动命令：模板不带启动命令时由脚本后台拉起（如 uvicorn）"] [live=存活探针URL（如 /healthz）]
#                                [sfs_id=SFS Turbo 文件系统UUID 或 @存着UUID的文件] [sfs_root=/] [sfs_path=/子路径] [sfs_ro=1] [sfs_cred=1]
92db8659-f980-4576-80ec-c7cf9b69348f:bbbb2222   name=imgA  mount=/home/gem   health=http://127.0.0.1:8091/health
cccc3333-1111-2222-3333-444455556666            name=imgB  mount="/data/vol 1"  health_cmd="curl -sf http://127.0.0.1:8080/ready"
# anzhu 新模板（11-28）：模板本身不带启动命令 → start_cmd 手动拉起、live=/healthz 判「应用启动」；业务就绪 = Codex 已启动 → init_cmd 先 POST /internal/v1/runtime/init（值内双引号写成 \"），再探 /readyz（不是 /healthz，见"坑"19/20）：
4cf9a1c4-fa9d-49ed-beb6-1bff6f03a822:777e36b5-1670-4342-9bb2-824e9b1200bc  name=anzhu  live=http://127.0.0.1:8080/healthz  start_cmd="cd /data0/www/htdocs/code && export ANZHU_AGENT_PLATFORM_BASE_URL='http://test-i.agent.platform.homeowner.ttb.test.ke.com' ANZHU_USER_ID='2000000090132301' ENVTYPE='dev' LOG_CONSOLE_ENABLED='false' PERSON_AGENT_ROOT='/data/person-agent' PERSON_AGENT_USER_ID='2000000090132301' PYTHONUNBUFFERED='1'; exec python3.12 -u -m uvicorn app.main:app --host 0.0.0.0 --port 8080"  health=http://127.0.0.1:8080/readyz  init_cmd="curl -s -o /dev/null -m 120 -X POST -H 'Content-Type: application/json' -d '{\"env\":{}}' -w '%{http_code}' http://127.0.0.1:8080/internal/v1/runtime/init"
# 模板自带启动命令 + create 时挂 SFS Turbo 的写法（键 agentsandbox.storage.sfs，见"坑"18；UUID 可放文件里用 @ 引用）——旧 anzhu 模板 060526aa 11-28 实测通过：
#060526aa-dfee-424c-ab65-b8bd94737334  name=anzhu  mount=/data/person-agent  health=http://127.0.0.1:8080/readyz  init_cmd="curl -s -o /dev/null -m 120 -X POST -H 'Content-Type: application/json' -d '{\"env\":{}}' -w '%{http_code}' http://127.0.0.1:8080/internal/v1/runtime/init"  sfs_id=@/root/agentsphere/turbo-id.txt  sfs_path=/anzhu
f48c3ab8-c3e3-46a4-96a0-f99ba23ffde5  name=aio    mount=/mnt/aio            health=http://127.0.0.1:8091/health   sfs_id=@/root/agentsphere/turbo-id.txt  sfs_path=/aio
```

- 逗号列表 `--images "refA,refB"` 只能带引用，挂载点/就绪探针/初始化/启动命令/SFS Turbo 走全局 `--mount-point` / `--health-url` / `--health-cmd` / `--init-cmd` / `--start-cmd` / `--live-url` / `--sfs-id` 等；不传 `--images` 则用 `--snapshots` / `--template` 的单镜像跑
- **不配挂载点 / 就绪探针 → 挂载、就绪两段记 `skipped(未配置…)`，create→挂载完成 / create→业务就绪 无样本**——考核项正是 create→挂载完成，所以挂载点必须配；就绪探针必须在沙箱内发起（网关不支持 `<port>-<sid>` 子域名路由，镜像里要有 curl，没有就用 `health_cmd`）
- **`health=` 必须是应用就绪口**：像 `/readyz` 这种"应用初始化完成后才 200"的接口；`/healthz`、`/healthcheck` 之类的存活口沙箱一起来就 200，只能说明进程活着（坑 19）
- **`init_cmd=`（或全局 `--init-cmd`）= 应用初始化**：挂载命中后先在沙箱内同步执行一次（耗时计入就绪段，detail 记 `init <耗时>s <退出码/末行输出>`），再轮询就绪探针。配了 `init_cmd` 必须配 `health=`/`health_cmd=`（起跑前检查）。create 链每次都跑；connect 链（pause 后内存快照恢复，应用状态还在）默认**不重跑**，`--pause-drop-memory` 冷启动时自动重跑，想每次恢复都重新初始化加 `--init-on-resume`
- **`start_cmd=` + `live=`（或全局 `--start-cmd` / `--live-url`）= 手动启动应用**：模板本身不带启动命令（create 后沙箱里只有 init + envd）时，脚本把这条命令写成脚本在沙箱内 `setsid nohup` 后台拉起，存活探针 `live=` 首次 200 记一段「**应用启动**」（issue = 下发拉起命令前，detail `spawn 0.028s poll19`），再走初始化/就绪；`create→业务就绪` 自然含这段。模板自带启动命令的镜像不要配（否则起两个进程抢端口）。恢复链默认 `skipped(内存快照恢复应用仍在)`；`--pause-drop-memory` 冷启动自动重跑，`--start-on-resume` 强制重跑。配了 `start_cmd` 必须配 `live=`（起跑前检查；就绪口在 init 前一直 503，不能当存活口）
- **`sfs_id=`（或全局 `--sfs-id`）让每台 create 都带 SFS Turbo 挂载 metadata**（官方 SDK「存储管理」的 `Sandbox.create(metadata=…)` 方式），`mount=` 同时就是 mountDir，所以挂载点必须在 `/home` `/mnt` `/data` `/tmp` 之下（平台限制，`/aio` 这种会被 400 拒）；模板自带存储的镜像（如 beiker 的 `/home/gem`）不用配
- 标签 `name=` 只用于显示（报告列头 / Excel 列头），缺省取模板 ID 前 8 位

**命令**：

```powershell
# 完整 6 轮（默认 --total 4000 --qps-list 10,50,100 --batch-size 100 --batch-interval 5 --phase-gap 5 --sla 3）
& $py lifecycle_ops_bench.py --mode phase --images "@images.txt"

# 先冒烟：2 镜像 × 10 QPS × 30 台，pause/kill 一次 10 台（1~2 分钟）——确认挂载点/就绪探针能命中、init 返回 200、pause/kill 无 429
& $py lifecycle_ops_bench.py --mode phase --images "@images.txt" --total 30 --qps-list 10 --batch-size 10

# 只跑考核轮（每镜像 100 QPS 各一轮）  /  批量间隔改 10s（测试模型口径，或大量 429 时）
& $py lifecycle_ops_bench.py --mode phase --images "@images.txt" --qps-list 100
& $py lifecycle_ops_bench.py --mode phase --images "@images.txt" --batch-interval 10
```

服务器上跑（测试机 120.46.81.102 的 `/root/agentsphere/lifecycle-ops/` 目录需同时有 `lifecycle_ops_bench.py` + `phase_excel.py`；`env.sh` 按被测镜像选——默认模板 / `env-anzhu.sh` / `env-aio.sh` 各对应一个模板，但 `--images` 给了引用就不看 env 里的 `TEMPLATE_ID`；6 轮 1.5~2 小时必须 nohup，重定向写法见"坑"10）：

```bash
cd /root/agentsphere/lifecycle-ops && source ../env.sh && export E2B_SANDBOX_URL="https://${E2B_SANDBOX_URL#https://}"
mkdir -p logs && nohup setsid /opt/e2b-env/bin/python lifecycle_ops_bench.py --mode phase --images @images.txt > logs/phase_$(date +%m%d_%H%M).log 2>&1 < /dev/null &
```

**产出**（文件名 `lifecycle_ops_<时间戳>_phase.*`）：

- `.txt` 控制台报告：头部（轮次计划、pause/kill 节奏、SLA；批量节奏 >1000 次/分钟时打 ⚠ 提示配额）→ 每轮：时长预估、各相开相/完成行、**逐台 4 行**、轮末汇总（18 个指标 n/P50/P90/P99/P100 + 达标判定、台数/成功率、节奏与发令延迟、失败/跳过、补杀；其中「应用启动」2 段 + create/connect→应用启动 2 项在没配 `start_cmd` 时为 0/—）→ **全程汇总**（6 轮并排：每格 n P50/P90/P99/P100，★ 考核轮，✗ 未达标；考核结论；失败/跳过合计；发令器延迟；泄漏）
- `.csv` 长表：`round,image,ref,qps,idx,sid,op,issue_ts,ret_ts,elapsed,status,detail,sched_ts,late_ms,batch`——op = create / echo / mount / start / ready / pause / connect / resume_echo / resume_mount / resume_start / resume_ready / kill，一行一个阶段（每台 12 行）；时间戳为 epoch 秒（µs 精度，可重建任意口径）；`elapsed` 仅 ok 行有效（skipped = −1）；`sched_ts`/`late_ms` = create/connect/pause/kill 的计划时刻与发令延迟
- `.meta.json`：命令/参数/镜像/轮次计划；每轮 `phases`（create/connect：T0、下发台数、实际 QPS、发令延迟分布；pause/kill：批数、批量、间隔、批表）+ 轮末汇总；泄漏；发令器延迟。**每轮结束即落盘**，中途断了已完成轮次的数据都在
- `.xlsx`（`phase_excel.py` 生成，6 个 sheet）：**汇总**（测试信息：时间/命令/测试模型/镜像/探针与判定/SLA/发令器；一、时延汇总 = 14 指标 × 各轮 n/P50/P90/P99/P100，考核轮 ★ 的三项 p90 格绿=达标 / 红=未达标；二、台数与成功率；失败/跳过逐轮；三、考核结论；四、节奏与发令器）、**分轮明细**（每轮 × 指标一行：n/min/P50/P75/P90/P95/P99/P100/mean/p90≤SLA）、**逐台明细**（每台一行 48 列：轮/镜像/QPS/序号/sandbox_id + 各阶段 批#/下发时刻/返回时刻/耗时（就绪段另有「初始化耗时」列，取自 detail 的 `init` 耗时）+ create→应用启动/create→挂载完成/create→业务就绪/connect→应用启动/connect→挂载完成/connect→业务就绪 + 结果 + 备注；6 轮 × 4000 = 2.4 万行）、**批量节奏**（pause/kill 每批：计划时刻/实际下发跨度/批下发延迟/返回 p50/p90/max/成功数）、**下发节奏**（create/connect 按秒：计划台数 vs 实际下发、该秒返回、在途）、**口径说明**
- `.errors.csv`（与 CSV 同名）：**所有报错单独一份**——每个非 ok、非 skipped 的阶段行（轮/序号/sandbox_id/阶段/下发返回时刻/状态/平台或 SDK 返回的原始信息/批#/记录时刻），逐行落盘；Excel 里对应「错误明细」sheet。detail 格式：`<SDK 异常文本> | status_code=429 | request_id=<x-request-id> | body=<平台原始响应 body> | headers={…}`（11-30 起：脚本启动时给 e2b SDK 的 `handle_api_exception` 打了包装，把生成客户端 Response 的 status_code/headers/content 挂到异常上，截 1000 字；平台错误 body 是 JSON `{"code":404,"message":"…","error_code":"AgentSphere.0301"}`，request_id 在 `x-request-id` 头；envd 命令类异常没有这些字段则只有 str(e)）。11-30 14:15 那轮 4000 台的 429 记录只有文本（当时还没这个包装）
- 只想重建 Excel 不重跑：`python phase_excel.py --csv <lifecycle_ops_*_phase.csv> [--out <报告.xlsx>]`（同名 `.meta.json` 自动带上；控制台同时打全程汇总表；meta 里没有的未完成轮次会被忽略）

**考核口径**：`--sla`（phase 默认 3.0）只判 **QPS = 100 的轮**（每镜像 1 轮，共 2 轮）的 **create→挂载完成 / pause / connect→挂载完成** 三项 p90 ≤ 3s——报告标"达标/未达标（考核）"；其余轮、其余指标（create / echo ok / 挂载 / 业务就绪 / connect / kill 单段，create→业务就绪 / connect→业务就绪）标"参考"。分位数只统计成功样本，成功率单独列；pause 失败的台 connect 记 skipped，不影响 kill。

**时长预算**（4000 台，不含各相尾部在途）：5s 间隔 → QPS 10 ≈ 20 min、QPS 50 ≈ 10 min、QPS 100 ≈ 8 min，6 轮 ≈ 1.5 h；10s 间隔 → ≈ 27 / 16 / 15 min，6 轮 ≈ 2 h。每台沙箱从 create 到 kill ≤ 一轮时长，`--ops-timeout`（默认 3600）作泄漏兜底够用。

## 新用户接入：把 5 处信息换成你自己的

拿到 skill 后按顺序改，改完先冒烟（`--count 1 --ttl-count 0 --skip-ttl`）再上量：

1. **Python**：任何装了依赖的 Python 3 均可——`pip install e2b e2b-code-interpreter`，把示例里的 `$py` 换成你的 python 路径（示例的 venv 路径只在本机有效）
2. **脚本路径**：skill 文件夹整个拷到哪里，命令就指向哪里的 `lifecycle_ops_bench.py`
3. **区域三件套**（只走环境变量，绝不写进脚本/文件）：
   - `E2B_API_KEY` = 你的 key：临时 `$env:E2B_API_KEY='<key>'`，永久 `setx E2B_API_KEY <key>`（重开终端生效）
   - `E2B_API_URL` = 你区域的 API 域名（示例 cn-southwest-2；**必须 `agentsandbox.` 前缀**，见"坑"1）
   - `E2B_SANDBOX_URL` = 你区域的沙箱网关域名（随区域开通信息下发，整体随区域换）
4. **模板 ID / 快照引用**：模板换成你自己的（`--template <ID>` 或 `setx TEMPLATE_ID <ID>`，**模板 ID 不跨区**，换区域连三件套整体换）；快照是平台侧资产，用 burst-create skill 的 `snapshot_probe.py --template <你的模板ID>` 盘点你自己的模板拿引用，引用必须拼成 `模板ID:快照ID` 复合串（裸快照 UUID 直接传 404，见"坑"7）；**phase 模式**把 2 个被测镜像写进 `images.txt`（每行 `引用 name=标签 mount=挂载点 health=应用就绪探针URL [init_cmd="应用初始化命令"] [start_cmd="启动命令" live=存活探针URL] [sfs_id=UUID]`，见「phase」一节），挂载点/就绪探针/初始化命令按镜像实际业务填（就绪探针用应用就绪口如 `/readyz`，应用要靠接口触发初始化的——如 anzhu 的 `POST /internal/v1/runtime/init` 启动 Codex——就配 `init_cmd=`；模板本身不带启动命令的——create 后沙箱里只有 init + envd——就配 `start_cmd=` + `live=` 由脚本后台拉起，坑 20）；模板本身没配存储的镜像用 `sfs_id=`（SFS Turbo 文件系统 UUID，或 `@文件` 引用存着 UUID 的文件）在 create 时挂，挂载点须在 `/home` `/mnt` `/data` `/tmp` 之下
5. **规模与时限**：`--count` 台数、`--sla` 达标阈值（默认 2s，phase 3s）、`--ttl`/`--ttl-count` 观察时长与台数按你的报告口径调；`--skip-ttl` 跳过 TTL 观察只测管理操作；phase 的 `--total`（每轮台数，默认 4000）、`--qps-list`（默认 10,50,100）、`--batch-interval`（默认 5）按测试模型调

## 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--template` | 92db8659…（env `TEMPLATE_ID`） | 被测模板（直拉） |
| `--snapshots` | 无 | 快照引用（templateID:buildID），逗号分隔或 `@refs.txt`；给了它就不看 --template；不足台数自动循环复用；管理操作和 TTL 两个阶段吃同一份引用 |
| `--images` | 无 | phase：镜像列表，**顺序即轮次顺序**。逗号分隔的引用（templateID 或 templateID:snapshotID），或 `@images.txt`（每行 `ref [name=标签] [mount=挂载点] [health=URL] [health_cmd="shell"] [init_cmd="shell"] [start_cmd="shell"] [live=URL] [sfs_id=UUID] [sfs_root=/] [sfs_path=/子路径] [sfs_ro=1] [sfs_cred=1] [storage_json='{…}']`，每个镜像可单独配挂载点/就绪探针/应用初始化/启动命令/create 时的 SFS Turbo 挂载）；不填则用 --snapshots/--template 单镜像 |
| `--count` | 5 | 管理操作阶段台数 |
| `--sla` | 2.0（phase 3.0） | 达标阈值（秒）：volley 拉起报告的达标率 / phase 各指标 p90 的考核线（只判 100 QPS 轮） |
| `--mode` | serial | serial=精准口径（队列深度=1）；**volley=并发（N 个 sandbox 同一瞬间执行同一操作）**；burst=独立流水并发对照（相位错开）；**load=定速加载（开环固定 QPS 持续下发到总台数，每快照一个子进程节拍器）**；**phase=分相串行（每轮 1 镜像 × 1 QPS 档 × N 台：create(定速)→pause(一次一批固定间隔)→connect(定速)→kill，镜像×QPS 多轮）** |
| `--ttl` | 180 | TTL 观察时长（秒，≥60） |
| `--ttl-count` | 3 | TTL 观察台数 |
| `--poll` | 2.0 | TTL 轮询周期（秒）= 销毁读数的观察粒度 |
| `--grace` | 300 | 到期后继续观察上限，超过报 not_observed |
| `--ops-timeout` | 3600（load 300） | 管理操作阶段沙箱自身 TTL（秒）；load/phase 下只是泄漏兜底（phase 单轮 ≈ 8~27 分钟，3600 够用） |
| `--ready-timeout` | 120 | create_verify/resume_verify 的 echo 重试上限（秒）；phase 下也是 echo / 挂载 / 就绪探针的上限（超时记 timeout，后续段 skipped） |
| `--keep` | 关 | 跳过 kill（默认每台流程末尾 kill 作为主动销毁参照） |
| `--qps` | 100 | load：固定的总 QPS（均摊到各快照，不整除时前几个各 +1） |
| `--total` | 500（phase 4000） | load：总台数，累计下发到即停（均摊到各快照）；phase：**每轮台数**（默认 4000） |
| `--bucket-seconds` | 1.0 | load：统计分档时长（秒）；1.0 = 每秒一档（累计 100/200/…/500 台各一档），另有全量合计列 |
| `--pause-retry` | 0 | load/phase：pause 失败后的重试次数（间隔 0.5s，等待计入 pause 耗时）；默认不重试，429 `too many inflight pausing` 直接记 fail（phase 下该台 connect 记 skipped）——用于测平台 pause 并发上限，开启后测的是带退避的业务成功率 |
| `--skip-pause` | 关 | load：只测 create→echo ok 一条线（每台 create→echo ok→kill），跳过 pause→connect→echo ok；Excel 标「只测 create→echo ok」，pause 线显示「未测」 |
| `--kill-retry` | 6 | load/phase：kill 被拒（账号级 429）后的重试次数，0.5s 起指数退避（上限 8s）；等待计入 kill 耗时、不影响 create→echo 读数；仍失败的进轮末补杀再父进程补杀 |
| `--phases` | create,pause,connect,kill | phase：本轮跑哪几相（逗号分隔，必须含 create 与 kill）。`--phases create,kill` = 只测 create（含 echo ok/挂载/就绪链）→ kill，pause/connect 整相跳过、不记 skipped 行（汇总里对应指标为 —，成功率显示 0.00 = 未测）。连续多轮无间隔：images 文件里同一引用重复 N 行（`name=x-R1..RN`），kill 相完成即起下一轮 create（只有 3s 发令提前量）。12-03 实测 create 200 QPS × 4000 → kill 100 台/10s，单轮 + 连续 2 轮 + 连续 5 轮共 8 轮：create/kill 全 100%，create→挂载完成 P90 0.41~0.42s 与轮次无关 |
| `--qps-list` | 10,50,100 | phase：create/connect 的 QPS 档位，逗号分隔，每个镜像按顺序各跑一轮（默认 → 每镜像 3 轮）；QPS=100 的轮为考核轮 |
| `--phases` | create,pause,connect,kill | phase：本轮跑哪几相，逗号分隔，必须含 create 与 kill。`--phases create,kill` 只测 create（含 echo ok/挂载/就绪链）→ kill，pause/connect **整相跳过、不记行**（汇总里为 —/0，TXT 有 ⚠ 提示）。例：`--phases create,kill --qps-list 200 --total 4000 --batch-interval 10 --phase-gap 10`（12-03 anzhu 实测：create 200 QPS → create→挂载完成 P90 0.41s，kill 100 台/10s 零拒绝；启动脚本 `run_anzhu_create_kill.sh`） |
| `--batch-size` | 100 | phase：pause/kill 一次下发的台数 |
| `--batch-interval` | 5.0 | phase：pause/kill 相邻两批的下发间隔（秒）。脚本默认 5s 并在启动时打 ⚠；100 台/5s ≈ 1200 次/分钟正好压着网关按用户限流（APIGW.0308 `limit:1200,time:1 minute`，"坑"12），每轮固定被拒几台。**12-01 用户定版：全部间隔 10s（`--batch-interval 10 --phase-gap 10`）——实测 4000 台 pause/kill 零 429、pause P90 1.79s（5s 时 2.06s），代价是轮墙钟 +6.5 分钟；正式轮按 10s 跑** |
| `--batch-mode` | open | phase：pause/kill 批量下发方式。open=开环，按固定间隔不等上一批返回（默认，对应"一次发 100、间隔 N 秒直到全部下发完"）；closed=闭环，上一批全部返回后再等间隔 |
| `--phase-gap` | 5.0 | phase：前一相全部完成后到下一相的间隔（秒） |
| `--mount-point` | 无 | phase：挂载探测的挂载点（如 `/home/gem`、`/mnt/aio`）；轮询沙箱内 `/proc/self/mountinfo` 首次命中该挂载点且挂载选项为 rw 即记"挂载完成"。`--images` 文件里可按镜像覆盖；不配则挂载阶段记 skipped、create→挂载完成 无样本。配了 `--sfs-id` 时它同时是 create 挂载的 mountDir，必须在 `/home` `/mnt` `/data` `/tmp` 之下（平台限制） |
| `--health-url` | 无 | phase：业务就绪探针 URL，沙箱内 curl 取状态码首次 200 即记"业务就绪"（网关不支持 `<port>-<sid>` 路由，必须在沙箱内发起）。**必须是应用就绪口**（如 `http://127.0.0.1:8080/readyz`：应用初始化完成后才 200；`/healthz` 这类存活口一直在 200，不能用来判业务就绪）。配了 `--init-cmd` 则先执行初始化再轮询。`--images` 文件里可按镜像覆盖；不配则就绪阶段记 skipped |
| `--health-cmd` | 无 | phase：自定义业务就绪探针（沙箱内 shell，exit 0 即应用就绪），优先于 --health-url（镜像没有 curl 时用） |
| `--init-cmd` | 无 | phase：应用初始化命令（沙箱内 shell）——**业务就绪 = 应用就绪**：挂载命中后先同步执行一次（如 anzhu 启动 Codex：`curl -s -o /dev/null -m 120 -X POST -H 'Content-Type: application/json' -d '{"env":{}}' -w '%{http_code}' http://127.0.0.1:8080/internal/v1/runtime/init`），再轮询就绪探针首次 200；耗时计入就绪段（detail 记 `init <耗时>s <退出码/末行输出>`，Excel 逐台明细有「初始化耗时」列），超时上限 max(60, `--ready-timeout`)，失败只记录、仍由探针判定。须配 `--health-url`/`--health-cmd`；`images.txt` 里 `init_cmd=` 可按镜像覆盖。connect 链默认不重跑（见 `--init-on-resume`） |
| `--init-on-resume` | 关 | phase：connect 链（pause 后恢复）也重跑 `init_cmd`；默认不跑——keep_memory 全量内存快照恢复后应用状态仍在（Codex 进程还在、`/readyz` 直接 200），只探就绪；`--pause-drop-memory` 冷启动时自动重跑 |
| `--start-cmd` | 无 | phase：应用启动命令（沙箱内 shell）——**模板本身不带启动命令时**由脚本在 create 后于沙箱内后台拉起应用（`setsid nohup bash /tmp/.lifecycle_start.sh`，日志 `/tmp/.lifecycle_start.log`），存活探针 `--live-url` 首次 200 记一段「应用启动」（含拉起耗时），之后再走 `init_cmd` / 就绪探针。如 anzhu：`cd /data0/www/htdocs/code && export …; exec python3.12 -u -m uvicorn app.main:app --host 0.0.0.0 --port 8080`。模板自带启动命令的镜像不要配（会起两个进程抢端口）。`images.txt` 里 `start_cmd=` 可按镜像覆盖 |
| `--live-url` | 无 | phase：应用存活探针 URL（如 `http://127.0.0.1:8080/healthz`），只用于 `start_cmd` 之后判"应用进程已起"；配了 `--start-cmd` 必须配（就绪探针在 init 前一直 503，不能当存活口）；`images.txt` 里 `live=` 可按镜像覆盖 |
| `--start-on-resume` | 关 | phase：connect 链（pause 后恢复）也重跑 `start_cmd`；默认不跑（keep_memory 内存快照恢复后应用进程还在，该段记 `skipped(内存快照恢复应用仍在)`）；`--pause-drop-memory` 冷启动时自动重跑 |
| `--pyserver-probe` | 关 | phase：aio 镜像专用——echo ok 后单独轮询 8091 python-server 的 `/health` 首次 200（CSV 记 `pyserver_health` 段，测试机时钟），就绪后在沙箱内读它的进程启动时刻（`/proc/<pid>/stat` + btime，沙箱时钟，CSV 记 `pyserver_start`），再记 `pyserver_ready`（进程启动 → /health 首次 200）；汇总多一项 `create→py-server就绪` 指标，Excel 逐台明细多三列。热快照里进程是快照打之前起的，"启动→就绪"反映的是原始实例的时间线；冷启动（start_cmd 拉起）时才是本次的真实启动耗时 |
| `--app-probe` | 关 | phase：aio 镜像专用——echo ok 后在沙箱内起 watcher（0.1s 一轮：7 个有端口的应用按 HTTP 应答——python-server 8091/health、nginx 8080、nodejs-repl 8092、mcp-server-browser 8100、code-server 8200、jupyter 8888、chrome-cdp 9222；Xvnc/websocat/dbus/fcitx5/openbox/autocutsel/log_tail/nodejs-repl-20/24 按 supervisord RUNNING），业务就绪后读回，CSV 每个应用一行 `app_<name>`（issue=create 下发，ret=该应用首次就绪，沙箱时钟）+ `app_watcher`（watcher 启动时刻）；Excel 多「各应用就绪」sheet（按应用 n/P50/P90/P99/P100 + 逐台）。热快照里应用在恢复时就已在跑，这些数主要是探测延迟（1~2s），冷启动时才是真实就绪时间 |
| `--sfs-id` | 无 | phase：create 时挂载 SFS Turbo 文件系统的 UUID（sfsTurboId，控制台 SFS Turbo → 文件系统 ID），所有镜像共用；给 `@文件`（如 `@../turbo-id.txt`）则读其首个非空行，UUID 不抄进命令行；`images.txt` 里 `sfs_id=` 可按镜像覆盖（同样支持 `@文件`）。配了它每台 create 都带 `metadata["agentsandbox.storage.sfs"]={"sfsTurboMounts":[…]}`，mountDir = 该镜像挂载点；不配则 create 不带存储 metadata（只能探到模板自带的挂载）。前提：模板出站网络为 VPC 模式 |
| `--sfs-root` | `/` | phase：SFS Turbo 共享根 shareRoot（须以 `/` 开头）；`images.txt` 里 `sfs_root=` 可按镜像覆盖 |
| `--sfs-path` | 无 | phase：SFS Turbo 共享路径 sharePath（共享根下的子路径，须以 `/` 开头；不传则省略该字段）；**可带占位符 `{idx}`（台序号 1 起）/ `{idx0}`（0 起），每台 create 带自己的子路径**（如 `/beike_anzhu/test{idx}` → 第 1 台 `/beike_anzhu/test1`，`mount=` 同样支持）；`images.txt` 里 `sfs_path=` 可按镜像覆盖 |
| `--sfs-ro` / `--sfs-cred` | 关 | phase：SFS Turbo 只读挂载（readOnly）/ 注入会话临时凭证访问该文件系统（withSessionCredential）；`images.txt` 里 `sfs_ro=1` / `sfs_cred=1` |
| `--storage-key` | `agentsandbox.storage.sfs` | phase：沙箱级存储挂载所在的 metadata 键（2026-11-28 对平台实测确认，其它键名被当普通 metadata 原样存回不生效；OBS 对应 `agentsandbox.storage.obs`）；`images.txt` 里 `storage_json='{…}'` 可整段自拼、`storage_key=` 按镜像改键 |
| `--probe-interval` | 0.2 | phase：echo/挂载/就绪探针的轮询间隔（秒）；阶段时延分辨率 ≤ 1 个间隔 + 命令耗时 |
| `--pause-drop-memory` | 关 | phase：pause 时 keep_memory=False（只保留文件系统，恢复时冷启动）；默认全量内存快照 |
| `--excel-final-only` | 关 | phase：不在每轮结束后重建 Excel，只在全部跑完后生成一次（逐台明细 2.4 万行时省时间） |
| `--finalize-load` <前缀> | 无 | load：父进程中途退出（如 SSH 断开）后，用子进程分片 `.w*.csv/.json` 重建合并 CSV/meta/Excel 并补杀泄漏；其余 load 参数照原命令传 |

## 输出解读

- 每台逐操作即时明细（`pause=0.42s` 一目了然），末尾按操作汇总分位数表
- volley 的 create 相输出完整拉起报告：计划拉起/SLA、成功率 + 总墙钟（发令->全部返回）、端到端 + 吞吐、create 下发时间与结束时间、逐台拉起延迟（按耗时升序）、分位数统计块（p50~p99.9/mean/stddev）+ SLA 达标率——口径与 burst_create 一致
- `create_verify` / `resume_verify`：同一探针（exec `echo ok`）、同一"锚点后多久真正可用"口径——读数 = 锚点返回 → 首条 echo 跑通，**含失败尝试与重试间隔**，attempt 次数在 detail；区别只在锚点：**create_verify 锚点 = create 返回**（回答"拉起之后多久真正可用"），**resume_verify 锚点 = resume(connect) 返回**（回答"恢复之后多久真正可用"），首条命令成功那一刻即为可用时刻。（历史 CSV 里的 `print_ok` = 旧名，语义同 create_verify）
- `restart=UNSUPPORTED`：当前 SDK/平台无 restart 接口，脚本标注而非报错——接口上线后自动开始测量
- `update_timeout`：运行中调 `set_timeout` 把 TTL 延长 60s（覆盖平台 updated 事件，与 create/pause/resume/kill 事件并列凑齐）；SDK 有此接口，平台若未支持会记 fail 而非 UNSUPPORTED
- `ttl_destroy` 读数 = 计划到期 → 观察到死亡；**含 0~poll 秒轮询粒度**，负值 = 提前回收
- `not_observed` = grace 内没死，这本身就是要上报的发现
- CSV 列：`phase,idx,sid,op,elapsed,status,off,detail`（off = 距该台流程起点的偏移，可还原时间线）
- **phase 模式**：每台 4 行（create 链 / pause / connect 链 / kill），格式 `阶段 下发时刻→返回时刻 耗时`，skipped 段只标原因；每段后缀 `pollN` = 挂载/就绪第 N 次轮询命中（N 越大越慢，分辨率见 `--probe-interval`），`init 14.512s 200` = 就绪段里的应用初始化耗时 + 退出码/末行输出（镜像配了 `init_cmd` 时才有；`失败(…)` = 命令本身异常，仍继续探就绪），`spawn 0.028s poll19` = 应用启动段里拉起命令本身的耗时 + 第 N 次存活探针才 200（镜像配了 `start_cmd` 时才有），`attemptN` = echo/pause/kill 第 N 次尝试才成功，`not_found` = kill 时台已不存在（记 ok）。轮末汇总 14 个指标的 n/P50/P90/P99/P100：★ 考核轮（QPS 100）的 create→挂载完成 / pause / connect→挂载完成 判"达标/未达标（考核）"，其余标"参考"；`—（无成功样本）` = 该段全部失败或 skipped（看下面的"跳过"行找原因）。`轮末补杀成功 N 台` 行 = kill 被拒到重试用尽的台在轮末补杀的结果，kill 成功率按批量 kill 计、不含补杀。全程汇总把 6 轮并排、✗ 标未达标的考核项
- phase CSV 列：`round,image,ref,qps,idx,sid,op,issue_ts,ret_ts,elapsed,status,detail,sched_ts,late_ms,batch`（op 见「phase」一节；一行一个阶段；`elapsed` 仅 ok 行有效）

## 统计原理（为什么这样测才"精准"）

**测什么**：每个管理操作一个独立计时窗口——`perf_counter` 在 SDK 调用发出前最后一个打点、返回后第一个打点。窗口内零打印、零日志、零额外网络调用，测到的就是这一次管理操作在控制面的端到端执行时间。

**怎么排除"下发队列"耗时**（关键设计）：
1. **串行默认模式**：任一时刻整个账号只有 1 个管理操作在途。平台管理面队列深度恒为 1，不存在排队——读数即纯执行耗时。
2. **volley 并发模式**（并发生命周期操作的严格口径）：N 个 sandbox 先全部 create 到位，然后**每个操作全员同时执行**——同一瞬间 50 个 sandbox 并发 pause、并发 verify、并发 resume、并发 kill。每个操作的读数 = "该操作在并发度=N 时的单台耗时分布"，操作间互不重叠、同一相内并发度恰好是 N。与 serial 相减得排队分量（11-11 冒烟 n=3：serial pause 0.60s → volley 0.89s，resume 0.64s → 1.13s）。
3. **burst 独立流水对照**：N 台各自跑完整链路、相位错开，测的是"N 个用户各自独立操作"的真实混合负载，墙钟含平台排队。
4. **状态核实与操作分离**：pause 的耗时只含 pause 调用本身；"状态真的变成 paused 了吗"用单独的 `verify_paused`（get_info）行记录，不污染 pause 读数。
5. **create_verify 与 resume_verify 同探针同口径，只换锚点**：都用 `commands.run("echo ok")` 循环重试直到成功。create_verify 从 **create 返回时刻**起算、resume_verify 从**该台 resume 返回时刻**起算，到首条命令成功为止（含中间失败尝试与 0.1s 重试间隔），首条成功那一刻 = 可用时刻——分别回答"拉起后多久真正可用"与"恢复后多久真正可用"。同快照并发还原未完成时，echo 请求会被平台 hold 到就绪才返回，读数即真实可用等待。（`print_ok` 为旧名，11-23 起改名 create_verify）
6. **TTL 销毁用双确认**：SDK 状态枚举只有 PAUSED/RUNNING，没有"已销毁"。网络抖动也会抛异常，所以连续 2 次轮询失败才判死，死亡时刻取**第一次**失败的时间戳，粒度误差 = ±一个轮询周期（--poll 可调小到 1s）。

## 坑

1. **域名必须 `agentsandbox.`**（agentsphere. 是平行后端，鉴权过但模板 404）
2. **命令要 `user="root", cwd="/root"`**：模板无普通用户账户
3. **SDK 无独立 resume()**：对 paused 沙箱 `Sandbox.connect(sid)` 即恢复，这就是 resume 的实测路径
4. **TTL 判死别用单次异常**：网络抖动同样抛异常，必须连续 2 次；也别指望 get_info 返回 DEAD 状态（枚举里没有）
5. **--ttl 最小 60**：平台下限；TTL 观察期间那几台别去动它，动了会刷新存活判定
6. **TTL 与管理操作用不同沙箱**：测 TTL 的台从头到尾只许轮询，保证"无操作干扰的自然到期"
7. **快照引用先冒烟**：引用 = `模板ID:快照ID` 复合串（平台发的裸快照 UUID 要手动拼模板前缀，裸传 404）；本网关快照管理 API（create/list）未发布，枚举快照用 burst-create skill 的 `snapshot_probe.py`。引用拉起已真机验证（11-11：1 引用×50 台、52 引用×各 1 台全通）——新引用仍建议 `--count 1 --skip-ttl` 先冒烟
8. **同快照并发 pause 偶发 500 NA.95600**（11-12 场景一实测 2/50，此前两轮 0/50——间歇性）：pause 500 后该台 resume 会 409 operation unacceptable（状态卡在过渡态），脚本标 dead 跳过其后续相，kill 仍正常。读数表会显示 resume 覆盖数 < 台数，属平台侧并发 pause 偶发缺陷，重跑即可恢复；写结论时要带上失败台数
9. **load 模式有两级平台 429**（11-25 实测，100 QPS 定速）：① `too many inflight pausing`——按快照/落点节点，只落在部分快照（500/1000/2000 台三轮都是同两个），另一些快照零失败；② 通用 `Rate limit exceeded, please try again later.`——**账号级、四个快照均摊**，pause 和 kill 同时被拒而 create/echo 不受影响。100 QPS 下累计约 1200 台（≈2300 次 pause+kill 请求、t+11s）开始出现，1300 台（t+13s）起 pause/kill **100% 被拒直到跑完**；1000 台以内未见。所以 `--total` 超过 ~1200 的轮次，后半段的 pause→connect→echo 是"无成功样本（—）"，这是平台配额不是脚本问题——要么把 `--total` 压到 1200 以内，要么开 `--pause-retry` 并接受 kill 也要重试，要么降 QPS 拉长时长。被拒 kill 的台由父进程补杀，TTL 300s 兜底；平台未发布 GET /sandboxes，核实泄漏用 `Sandbox.kill(sid)` 返回 False=已不存在。**只测 create 线（`--skip-pause`，kill 100/s）复测 3000 台**：恰好 1200 次 kill 成功后从 t+12.9s 起 100% 被拒、封锁 ≥40s（流程内 7 次重试全落空），之后约 20 次/秒能陆续通过——推测账号级 ≈1200 次 pause+kill / 滚动 1 分钟配额；create/echo 完全不受影响（3000 台 30 秒内 p50 0.90 / p90 0.95 / p99 1.03s 一条直线，echo 全部首次即通）。所以 **--total 超 1200 的轮次必须接受 kill 大量被拒**（不影响 create→echo 读数，只是收尾慢、沙箱多活 ~1 分钟）
10. **nohup 启动务必 `> logs/x.log 2>&1 < /dev/null`**：少写 `2>&1` 时 SSH 断开 → stdout 管道破裂 → 父进程在心跳 `print(flush=True)` 处抛 BrokenPipeError 退出（子进程是独立进程会跑完并留下 `.w*.csv/.json`）。已加保护（写失败只关屏幕输出），但若父进程已死，用 `--finalize-load <前缀>` + 原 load 参数重建合并 CSV/meta/Excel
11. **跨轮次比 create→echo 只能同流程比**（11-26 从 500/1000/2000 全链路 vs 3000/4000 仅 create 线的历史 CSV 复核）：全链路轮次的 create→echo 偏高（p50 1.01~1.04 vs 0.905）**只发生在被 `too many inflight pausing` 的那两个快照上**（c5ec34cd/e3387b35 p50 1.16~1.37，"等可用"段 +0.25~0.46s），另两个快照 p50 0.905~0.919 与仅 create 线完全一致；create 调用本身五轮都是 ~0.055s。即同一快照上在途的 pause/resume 会拖慢该快照新 create 的就绪，而账号级并发/累计台数不影响 create 线（3000/4000 台 40s 内一条直线；2000 台那轮 t+13s 起 pause/kill 被全拒后 2 秒内回落到 0.905）。写报告时勿把全链路轮次的 create→echo 与 `--skip-pause` 轮次直接比，更不要得出"台数越多越快"
12. **phase 批量间隔：测试模型写 10s、测试方法写 5s（两处）**——脚本默认 **5s**（`--batch-interval`），启动时打 ⚠：100 台/5s = 1200 次/分钟正好压着坑 9 的账号级 pause+kill ≈1200 次/滚动分钟 配额；100 QPS 轮的 connect 相只有 ~40s + 尾部，pause 相末尾、connect 相、kill 相开头可能落在同一个滚动分钟里，kill 早期就会被 429（`--kill-retry` 默认 6 次退避兜得住，但等待计入 kill 耗时、会抬高 p90）。要严格按测试模型口径、或冒烟时见到大量 429，就改 `--batch-interval 10`（600 次/分钟，安全），报告里写明用的是哪个间隔
13. **phase 每轮只用一个镜像 → 100 路 pause 同时打同一快照**：坑 9 的 `too many inflight pausing`（按快照/落点节点）在 phase 下比 load 更集中；`--pause-retry` 默认 0 → 429 直接记 `fail(…)`，该台 connect 记 `skipped(pause未成功)`，成功率下降但 p90 只算成功样本。先冒烟看有没有 429：要"业务成功率"口径就开 `--pause-retry 2~3`（0.5s 间隔，等待计入 pause 耗时，p90 会抬高）；要"平台裸性能"就保持 0 并在报告里写明失败台数
14. **挂载点 / 就绪探针必须配，且探针要在沙箱内发起、必须是应用就绪口**：网关不支持 `<port>-<sid>` 子域名路由，`--health-url` 是在沙箱内跑 `curl -s -o /dev/null -w '%{http_code}' -m 3 <url>` 取状态码（镜像里得有 curl；没有就用 `--health-cmd` 自定义 shell，exit 0 即就绪）。挂载点按镜像配（`images.txt` 的 `mount=`，含空格要加引号），匹配 `/proc/self/mountinfo` 第 5 列（已还原 `\040` 等转义）且挂载选项含 `rw`。不配则该段 `skipped(未配置…)`，create→挂载完成 无样本——而考核项就是它；挂载超时的台就绪段记 `skipped(挂载未命中)`
15. **phase 的段时延口径别混着比**：echo 是"create/connect 返回后立即下发、失败按 `--probe-interval` 重试到 `--ready-timeout`"，读数含重试；挂载/就绪是轮询首次命中，分辨率 ≤ 1 个 `--probe-interval`（默认 0.2s）+ 一条命令耗时；就绪从挂载命中后才开始、含 `init_cmd` 应用初始化的耗时（初始化是同步命令，上限 max(60, `--ready-timeout`)）；pause/kill 的耗时含 `--pause-retry`/`--kill-retry` 的等待；kill 的 `not_found` 记 ok；kill 成功率 = 批量 kill 成功台数 / pause 成功台数，**不含轮末补杀**。与 volley/burst 的 `create_verify`（锚点 = create 返回、重试到首条 echo 通）相比，phase 的 echo ok 是同一思想但单段计时，create→业务就绪 是端到端口径
16. **phase 是单进程单事件循环**：4000 台 / 100 QPS 下每秒起 100 条链、每台 2~3 个探针轮询，全在一个事件循环里；轮末/全程的"发令器事件循环延迟"p99 > 50ms 打 ⚠ = 压测机自己排队、读数含客户端延迟（同 load），先排除再下平台结论。逐台打印 6 × 4000 × 4 行 ≈ 10 万行——务必重定向到文件（坑 10 的 nohup 写法）；Excel 逐台明细 2.4 万行生成要几十秒，6 轮全程用 `--excel-final-only` 只在末尾生成一次（中途想看就另开 `phase_excel.py --csv`）
17. **phase 时长与中断恢复**：4000 台 6 轮 ≈ 1.5 h（5s 间隔）/ ≈ 2 h（10s 间隔），沙箱 TTL 3600 够用；meta.json 每轮结束落盘、CSV 逐行落盘，中途断了已完成轮次的数据都在——`python phase_excel.py --csv <…>_phase.csv` 重建 Excel（未完成的轮次不在 meta 里会被忽略），断在 kill 相的沙箱由 TTL 兜底。服务器上跑要同步上传 **`phase_excel.py`（新文件）** + 更新后的 `lifecycle_ops_bench.py` / `make_excel.py`；`env.sh` 里 `E2B_SANDBOX_URL` 若缺 `https://` 前缀，先 `export E2B_SANDBOX_URL="https://${E2B_SANDBOX_URL#https://}"`（SDK 拼不出 URL 会直接报错）
18. **create 时挂 SFS Turbo：键名、挂载目录、UUID 三个坑**（11-28 对平台实测，官方 SDK「存储管理」只给了 OBS 的 create 示例）：① metadata 键是 **`agentsandbox.storage.sfs`**（值 `json.dumps({"sfsTurboMounts":[{sfsTurboId, shareRoot, sharePath, mountDir, readOnly, withSessionCredential}]})`，字段同 `Template.build` 的 `storage_config.sfsTurboMounts`）；猜的 `…storage.sfsturbo` / `…sfsTurbo` / `…sfs-turbo` 平台**不报错**、当普通 metadata 原样存回（`GET /sandboxes/{id}` 的 `metadata` 能看到、`storageConfig` 仍为 `{}`），所以"没报错但没挂上"先查键名。② **mountDir 只允许 `/home` `/mnt` `/data` `/tmp` 之下**（`400 … mountDir must start with /home, /mnt, /data or /tmp`，按路径段匹配：`/aio`、`/data0/x`、`/home.gem` 都被拒）——业务写死 `/aio` 就在镜像里 `ln -s /mnt/aio /aio`；`shareRoot` 须以 `/` 开头，`sharePath` 可省。③ `sfsTurboId` 必须是**文件系统 UUID**（控制台 SFS Turbo → 文件系统 ID，不是 `192.168.0.2:/beiker1` 这种导出地址），平台拿到后自己去查 NFS 地址：不存在的 UUID 报 `500 ACTIVATE_FAILED … resolve SFS Turbo NFS addresses failed … no privileges to operate`。前提是模板出站网络为 VPC 模式（`networkMode=private`，aio/anzhu 模板实测满足）。模板级挂载（`Template.build(storage_config=…)`）的镜像（如 beiker 的 `/home/gem`）create 不用带 metadata；沙箱记录里的 `storageConfig` 只反映 create 时注入的。④ **11-28 anzhu 单台实跑通过**（`sfs_id=@/root/agentsphere/turbo-id.txt`，shareRoot `/` + sharePath `/anzhu` → 沙箱内 `192.168.0.3:/anzhu nfs 1.0T` 挂在 `/data/person-agent`，可写）：create 0.562s（不带存储 ~0.1s，平台把 NFS 挂载算在 create 里）、echo ok 0.057s、挂载 0.049s、就绪(/healthz——旧口径，只表示 HTTP 活了；业务就绪的正确量法见坑 19) 0.635s → **create→挂载完成 0.668s、create→业务就绪 1.304s（/healthz 口径）**；pause 0.707s；connect 0.075s → echo 0.284s、挂载 0.012s、就绪 0.078s → connect→挂载完成 0.372s；kill 0.087s；全部成功。挂载是 create 返回后几十毫秒才出现在 mountinfo，正好由挂载探测计到
19. **业务就绪 = 应用就绪：anzhu 用 `/readyz` + `init_cmd`，不要用 `/healthz`**（11-28 看应用代码 + 单台实测定版）：anzhu 的 `/healthz`、`/healthcheck` 是纯存活口，沙箱一起来就 200（uvicorn 在跑），但此时应用没初始化——`/readyz` 还是 503、Codex 也没启动。应用的就绪语义：`POST /internal/v1/runtime/init`（body `{"env":{}}`，`env` 可覆盖 `ANZHU_AGENT_PLATFORM_BASE_URL` 等环境变量）→ `lifecycle.initialize()` 拉起 Codex 子进程（`codex --config model='deepseek-v4.1-flash' --config model_provider='volcengine-coding-plan' …`，uvicorn 的子进程）→ 再向 `ANZHU_AGENT_PLATFORM_BASE_URL`（镜像里是 `http://test-i.agent.platform.homeowner.ttb.test.ke.com`）同步 `/pa/config`（代码写死 `urlopen(timeout=10)`）→ 置 ready，`/readyz` 才 200（`{"errno":0,"errmsg":"ok"}`）。所以 images.txt 里 anzhu 配 `health=http://127.0.0.1:8080/readyz` + `init_cmd="curl … -X POST … /internal/v1/runtime/init"`，脚本在挂载命中后先同步跑 init（detail `init 16.276s 200`），再探 `/readyz`。**单台实测（11-28 15:03，cba4a435）**：create 0.486s → echo ok 0.070s → 挂载 0.050s → 就绪 16.296s（其中 init 16.276s：时间线里 Codex 子进程 ~0.7s 就起来了，之后一直在等平台配置同步超时才置就绪）→ **create→挂载完成 0.607s、create→业务就绪 16.903s**（同口径下 /healthz 量到的 1.304s 只是"HTTP 活了"）；pause 1.066s；connect 0.085s → echo 0.327s、挂载 0.012s、就绪 0.084s（内存快照恢复后 Codex 进程还在、`/readyz` 直接 200，不重跑 init）→ connect→业务就绪 0.509s；kill 0.063s；全部成功。注意 init 的 14.5~16.3s 是**测试环境放大**——沙箱访问不到贝壳测试环境的平台域名，应用要等超时后才降级就绪；生产环境平台可达时应在 1~2s 量级（未实测）。想量"生产口径"：在 init_cmd 的 body 里用 `env` 覆盖 `ANZHU_AGENT_PLATFORM_BASE_URL` 指向沙箱可达的平台地址；想只量"Codex 进程起来"：改 `health_cmd="pgrep -f codex_cli_bin >/dev/null"`（init 后 ~0.7s 即命中）。配了 `init_cmd` 的镜像就绪段上限 = max(60, `--ready-timeout`)，init 本身失败只记 detail、仍由探针判定；4000 台 × 100 QPS 下 create 相尾部在途会多 ~16s。**anzhu 进程结构（11-28 沙箱内实测，工具 `agentsphere-bench\server\procs_full.py`，服务器 `/root/agentsphere/procs_full.py`）**：`/sbin/init`(1) → `/opt/sandbox-runtime/bin/envd -port 49983`(99，沙箱运行时，监听 `[::]:49983`) → 模板启动命令 `python3.12 -u -m uvicorn app.main:app --host 0.0.0.0 --port 8080`（cwd `/data0/www/htdocs/code`，envd 直接拉起，监听 `0.0.0.0:8080`，env 里有 `PERSON_AGENT_ROOT=/data/person-agent`、`ANZHU_AGENT_PLATFORM_BASE_URL`）；init 后 uvicorn 再拉 `codex --config model='deepseek-v4.1-flash' --config model_provider='volcengine-coding-plan' … --config sandbox_mode='danger-full-access' … app-server --listen stdio://`（`app/adapters/codex/engine.py`，JSON-RPC 走 stdio 管道，18 线程 ~93MB RSS），同时在 `127.0.0.1` 随机端口起一个 OTLP 接收器（`app/adapters/codex/request_timing.py`，收 codex 的 logs/traces 量模型请求耗时）；codex 还会 fork `git -C $CODEX_HOME/.tmp/plugins-clone-* reset --hard refs/codex/curated-sync` 同步插件，`CODEX_HOME=/data/person-agent/runtime-state/codex` 在 SFS Turbo 挂载上（NFS 上 D 状态 6~11s+，init 返回后仍在跑）。两点提醒：codex 的命令行里带着模型 provider 的 Key（`ps` 可见）；所有沙箱 create 时挂的是同一个 Turbo 路径 `/anzhu` → `runtime-state/`（auth.json、多套 sqlite+wal、skills、插件 tmp）看起来是**共享**的，放量前先确认要不要按沙箱/用户分目录
20. **模板不带启动命令 → 用 `start_cmd` 让脚本手动拉起应用并计时**（11-28 实测，anzhu 新模板 `4cf9a1c4` / 快照 `777e36b5`）：用 `4cf9a1c4:777e36b5` 和不带快照的 `4cf9a1c4` 各建 1 台，沙箱里都只有 `/sbin/init` + `envd`，8080 没人监听（旧模板 060526aa 是 envd 直接拉起 uvicorn 的）；平台 API `GET /templates/{id}` 只返回 `aliases`，看不到 startCmd；在同一台沙箱里手动执行启动命令，uvicorn 几秒就起来（`/healthz` 200、`/readyz` 503 等 init）。所以按用户口径"手动执行启动命令、记录时间"：images.txt 配 `live=http://127.0.0.1:8080/healthz` + `start_cmd="cd /data0/www/htdocs/code && export ANZHU_AGENT_PLATFORM_BASE_URL='http://test-i.agent.platform.homeowner.ttb.test.ke.com' ANZHU_USER_ID='2000000090132301' ENVTYPE='dev' LOG_CONSOLE_ENABLED='false' PERSON_AGENT_ROOT='/data/person-agent' PERSON_AGENT_USER_ID='2000000090132301' PYTHONUNBUFFERED='1'; exec python3.12 -u -m uvicorn app.main:app --host 0.0.0.0 --port 8080"`，脚本写成 `/tmp/.lifecycle_start.sh` 用 `setsid nohup bash` 后台拉起（stdout/stderr 必须重定向到文件，否则 envd 等管道关闭不返回），存活探针首次 200 记一段「应用启动」，再走 init_cmd → /readyz。**单台实测（11-28 22:06，f06c00c3，不挂载）**：create 0.258s → echo ok 0.165s → **应用启动 4.463s**（spawn 0.028s，第 19 次轮询 /healthz 才 200 ≈ uvicorn 冷启动 4.4s）→ 业务就绪 11.772s（init 11.748s 200）→ **create→应用启动 4.886s、create→业务就绪 16.658s**；pause 1.301s；connect 0.103s → echo 0.332s → 启动 skipped(内存快照恢复应用仍在) → 就绪 0.077s（/readyz 首探即 200）→ connect→业务就绪 0.511s；kill 0.099s；全部成功。注意：① 不挂载时 `/data/person-agent` 不存在，uvicorn 照样能起、init 照样 200（runtime-state 落本地盘），这次 init 11.7s 比挂 NFS 时的 14.5~16.9s 快（单次观察，可能与 codex 状态文件/插件同步走本地盘有关）；② 恢复链默认不重跑 start_cmd（内存快照里 uvicorn/codex 都在），`--pause-drop-memory` 冷启动才重跑；③ 模板到底有没有配 start_cmd 以平台为准——用户说配了但沙箱里没跑，放量前最好再确认一次模板构建参数；模板修好后把 `start_cmd=`/`live=` 去掉即可，其余不变。**起来过程的文件 I/O（11-28 用 `agentsphere-bench\server\trace_io.py` = 沙箱内 inotify 全盘监听 + 阶段前后快照 diff 实测，服务器 `/root/agentsphere/trace_io.py`；原始数据落 `/root/agentsphere/io_trace/<ts>_<sid>/`，`io_report.py <目录> --lifecycle-csv <phase.csv>` 出 Excel/Word/Markdown 报告）**：启动段（uvicorn → /healthz 200，6.4s）读 `app/**/*.py` ~50 个 + `config/{profile.example.json,a2ui/*.json}` + 系统库 ~2100 个文件，**写 ~1650 个 `.pyc`**（镜像没预编译字节码，`/usr/local/lib/python3.12/**` ~1500 + `app/**/__pycache__` 57，每个先写 `.pyc.<pid>` 再 rename）——这是冷启动 4.5~6.4s 的大头，镜像里 `python3.12 -m compileall` 预编译能砍掉；再新建 `data0/www/htdocs/code/data/logs/{app_info.log,app_error.log}` 和 `/data/person-agent/control/{state.sqlite(+wal/shm),owner.lock}`。init 段（→ /readyz，11.9s）**新建 5555 个文件 85 MB**，几乎全是 codex 初始化 CODEX_HOME=`/data/person-agent/runtime-state/codex`：5 个 sqlite（state_5 的 WAL 2.1MB、logs_2、memories_1、goals_1、queue_1 + 32KB shm）、auth.json（含 Key，别 cat）、installation_id、`tmp/arg0-linux/*/.lock`、系统技能 `skills/.system/{imagegen,openai-docs,skill-creator,skill-installer,review-agent}`，以及**插件市场 git clone**（`.tmp/plugins-clone-*` → rename `.tmp/plugins`：`.git/objects/pack` 26MB + index 845KB + ~50 个插件目录 ~5400 文件 ~55MB，zoom/public-equity-investing/nvidia/cloudflare…，+3s 开始 +8s 写完，和 init 并行）；读 `/usr/share/ca-certificates/mozilla` 148 个（HTTP 客户端加载信任链）、git 模板、`/etc/host.conf`。不挂载时这些全落本地盘；挂 SFS Turbo 时 CODEX_HOME 在 NFS 上，这 85 MB/5500 文件全走 NFS——就是坑 19 里 git 子进程 D 状态 6~11s、init 慢 3~5s 的来源。放量前要么把插件市场/系统技能预置进镜像或模板级 CODEX_HOME、要么关掉 codex 的插件同步，要么保证 CODEX_HOME 在本地盘。**插件市场是从外网 GitHub 下的（11-28 `net_check.py` 实测）**：`https://github.com/openai/plugins.git`（marketplace 名 openai-curated / Codex official），codex 先 `git ls-remote` 再 `git fetch --depth=1 --no-tags <sha>:refs/codex/curated-sync` + `reset --hard`，commit 记在 `.tmp/plugins.sha`（62 个插件、磁盘 105MB）；沙箱直连外网无代理（DNS 169.254.169.253），但 GitHub 很不稳定（四次实测：~5s 完成 / SYN_SENT 卡住 / 60s 未完成 / 9.2s 完成；github.com、raw.githubusercontent.com 有时 8s 超时），`/readyz` 不等它。其他外联：`ark.cn-beijing.volces.com`（模型 API，可达）、`agent-otel.ke.com:4318`（LANGFUSE/OTEL，不通）、`test-i.agent.platform.homeowner.ttb.test.ke.com`（平台 /pa/config，不通→10s 超时）。4000 台 × 82MB ≈ 328GB 从 GitHub 拉不现实——预置到镜像或关掉同步
21. **首轮 4000 台实跑（11-30 14:15，QPS 100，热快照 `f8299934:ac1a3716`，每台挂自己的 Turbo 子路径 `/beike_anzhu/test{idx}` → `/data/person-agent`，env-anzhu.sh + 全局参数、不给 `--images`）**：命令见本节「命令」；总墙钟 498s（create 41.5s → pause 197s → connect 41s → kill 196.5s），**三项考核全部达标**：create→挂载完成 n=4000 P50 0.385 / **P90 0.457** / P99 0.586 / P100 2.812；pause n=3999 0.789 / **0.837** / 1.055 / 1.760；connect→挂载完成 n=3999 0.412 / **0.519** / 0.647 / 1.931。其余：create 0.298/0.365/0.511/2.757，echo ok 0.045/0.066/0.093/0.159，挂载 0.035/0.053/0.086/0.112，业务就绪（/readyz）0.144/0.165/0.189/0.293，create→业务就绪 0.533/0.602/0.718/2.942，connect 0.064/0.082/0.134/1.593，恢复后 echo 0.329/0.436/0.559/1.009，恢复后就绪 0.075/0.089/0.110/0.543，connect→业务就绪 0.489/0.594/0.725/2.024，kill 0.058/0.086/0.141/0.576。成功率 create 100% / pause 99.98%（1 台 `429: Rate limit exceeded` 第 13 批，账号级限流贴边；connect 记 skipped）/ connect 100% / kill 100%，无泄漏。发令器 p99 1.1ms / max 358ms。100 QPS 下 create 最慢 2.76s、P99 0.51s——比 1 台时的 0.13s 高，是平台在 4000 台并发 create+挂载下的排队。产物：`Desktop\Agentsphere\beiker\anzhu\lifecycle_ops_20261130_141510_phase.{csv,errors.csv,xlsx,txt,meta.json}` + `结果摘要_20261130_q100_4000.md`。注意口径：热快照（create 即就绪，不代表冷启动）+ 挂载脑裂未解决（只验了探针）；pause 不重试是裸平台行为。那轮唯一的 429 只留下 `429: Rate limit exceeded, please try again later.`（SDK 原文），15:00 起脚本已给 SDK 异常补上 request_id / body / headers（见「产出」的 `.errors.csv` 说明），下次跑就能看到平台的 `error_code` 和 request_id

## 新模板/新环境接入清单（执行前逐项确认并声明）

| 必传项 | 传法 | 不传时的默认（执行时标注【默认】） |
|---|---|---|
| 模板 ID | `--template <ID>` 或 env `TEMPLATE_ID` | 92db8659…（pilotdeck） |
| 区域三件套 | env `E2B_API_URL` / `E2B_SANDBOX_URL` / `E2B_API_KEY` | cn-southwest-2 + 用户级 E2B_API_KEY |

硬规则：模板 ID 不跨区；换区域三件套整体换；新模板先 `--count 1 --ttl-count 0 --skip-ttl` 冒烟。

## 测试人员速查

| 你要测什么 | 命令 |
|---|---|
| pause/resume/kill 纯执行耗时 | `lifecycle_ops_bench.py --skip-ttl`（serial） |
| **N 台并发生命周期管理**（并发 pause/resume/kill） | `lifecycle_ops_bench.py --mode volley --count 20 --skip-ttl` |
| N 个快照并发生命周期 | `lifecycle_ops_bench.py --snapshots @refs.txt --mode volley --count 30 --skip-ttl` |
| **定速加载**（4 快照总 100 QPS → 500 台，每秒一档） | `lifecycle_ops_bench.py --snapshots @snapshots.txt --mode load` |
| 改 QPS / 总台数 | 加 `--qps 200 --total 1000` |
| 只测 create→echo ok（跳过 pause 线；总台数 >1200 时用） | 加 `--skip-pause --total 3000` |
| **★ 分相串行 6 轮**（2 镜像 × 10/50/100 QPS × 4000 台，每轮 create→pause→connect→kill，逐台 7 阶段时刻） | `lifecycle_ops_bench.py --mode phase --images "@images.txt"` |
| 分相串行冒烟 / 只跑考核轮 / 批量间隔改 10s | 加 `--total 30 --qps-list 10 --batch-size 10` / `--qps-list 100` / `--batch-interval 10` |
| 单台验证 create 时 SFS Turbo 挂载（挂载点必须在 /home /mnt /data /tmp 下） | `--mode phase --images "@images.txt" --total 1 --qps-list 10 --batch-size 1`（images.txt 里配 `mount=/mnt/aio sfs_id=@/path/turbo-id.txt`，或加 `--sfs-id @/path/turbo-id.txt --mount-point /mnt/aio`；坑 18） |
| 单台验证业务就绪 = 应用就绪（init → 就绪探针） | 同上，images.txt 里该镜像配 `health=http://127.0.0.1:8080/readyz init_cmd="curl … -X POST … /internal/v1/runtime/init"`（坑 19）；看就绪段 detail `init 14.5s 200` 与 create→业务就绪 |
| 模板不带启动命令、脚本手动拉起应用并计时 | 同上，images.txt 里该镜像再配 `live=http://127.0.0.1:8080/healthz start_cmd="cd /data0/www/htdocs/code && export …; exec python3.12 -u -m uvicorn app.main:app --host 0.0.0.0 --port 8080"`（坑 20）；看「应用启动」段 `spawn 0.028s poll19` 与 create→应用启动 / create→业务就绪 |
| 重建分相串行 Excel（不重跑） | `python phase_excel.py --csv <lifecycle_ops_*_phase.csv> --out <报告.xlsx>` |
| TTL 到期多久真回收 | `lifecycle_ops_bench.py --skip-ops --ttl 120` |
| 排队分量差分 | 同参数跑一轮 volley/burst + 一轮 serial，p50 相减 |
| 精细销毁时刻 | 加 `--poll 1`（粒度 ±1s，轮询更密） |
