---
name: agentsphere-burst-create
description: AgentSphere 沙箱并发拉起压测。发令枪口径：N 个协程先全部就位，同一瞬间（asyncio.Event 一次 set）齐发 create，统计单请求时延（协程内发出→返回）的 min/p50/p75/p90/p95/p99/p99.9/max/mean/stddev（线性插值分位数）、成功率、吞吐（成功数 ÷ 发令→全部返回墙钟）、SLA 达标率与直方图；失败样本不计入时延分布、单独打印明细。拉起来源两种：模板直拉（--template，最新状态）与快照引用（--snapshots 逗号分隔或 @文件，引用必须 模板ID:快照ID 复合格式，数量不足 count 自动循环复用；N 个快照各拉 1 台 = 多快照分散交付，1 个快照循环拉 N 台 = 同源并发恢复）。附带 snapshot_probe.py 按模板盘点快照（快照=build，走 GET /templates/{id}，产出可直接 @引用的清单文件）。当用户要压测沙箱并发创建、批量拉起、快照恢复并发、瞬时容量/热池承压、统计创建延迟分位数、对比"多快照分散 vs 同源循环"交付速度时使用此技能。
---

# AgentSphere 并发拉起压测（模板直拉 / 快照引用 / 多快照分散）

主脚本 `burst_create.py`（并发拉起）+ 辅助工具 `snapshot_probe.py`（按模板盘点快照、生成引用文件）。

## 客户场景

- **容量压测**：平台高峰期能否承受 N 个用户同时开沙箱（同一瞬间并发 = 最恶劣情况）
- **批量交付**：活动/开学季一次性交付 N 个同规格环境
- **快照恢复速度**：从快照拉起的交付时延分布（快照 = 带状态镜像，比裸模板重）
- **多快照分散 vs 同源循环**：N 个用户各分到一个不同快照（分散还原，互不拖拽）vs N 个用户抢同一个快照（同源排队）——两种投放策略的交付体验差距

## 环境准备

```powershell
# venv（本机已知可用）
$py = "C:\Users\Administrator\agentsphere-demo\venv\Scripts\python.exe"

# 三件套（key 不落盘，走环境变量；换区域改 URL 即可）
# E2B_SANDBOX_URL 的正确值以 burst_create.py / snapshot_probe.py 头部
# os.environ.setdefault 里的默认网关域名为准（抄那里的，别手拼）
$env:E2B_API_URL    = "https://agentsandbox.cn-southwest-2.myhuaweicloud.com"
$env:E2B_SANDBOX_URL = "<你区域的沙箱网关域名，原值见脚本头部默认>"
$env:E2B_API_KEY    = "<你的key>"     # setx E2B_API_KEY <key> 可永久
```

依赖：`pip install e2b e2b-code-interpreter`（venv 已装；`snapshot_probe.py` 另用 `httpx`）。

## 快速开始（实测定版命令序列，11-23/11-25 全通）

```powershell
# 0) 冒烟：3 台确认环境通（约 1 分钟）
& $py burst_create.py --count 3

# 1) 盘点模板下有多少快照（快照=模板的 build），列出全部快照 ID 并生成引用文件
& $py snapshot_probe.py --template <模板ID>          # --all-builds 连 error 的也列出

# ★ 场景一（实测定版）：同一模板直拉 50 台（最新状态，非快照）
& $py burst_create.py --template bb468965-b760-451e-ab47-e04930296073 --count 50

# ★ 场景二（实测定版）：N 个快照各拉 1 台（多快照分散交付）
#    引用文件 = 第 1 步 snapshot_probe 产出；PowerShell 里 @文件 必须带引号，否则被当数组展开
& $py burst_create.py --snapshots "@snapshots_found.txt" --count 50 --sla 2.0 --keep --timeout 3600

# 3) 1 个快照循环复用拉 50 台（同源并发；引用=模板ID:快照ID 复合串，见"坑"3/7）
& $py burst_create.py --snapshots "<模板ID>:<快照ID>" --count 50 --sla 2.0

# 4) 上量：100 台瞬时并发（11-25 实测 100/100）
& $py burst_create.py --template <模板ID> --count 100 --sla 2.0
```

## 模板直拉 vs 快照引用：机制差异与着重测试点

### 下发执行机制（怎么跑的）

- **发令枪**：先为 N 台各建一个协程，全部 `await` 在同一个 `asyncio.Event` 上就位；`gun.set()` 一次唤醒全部——N 个 create 在同一瞬间齐发，这就是"最恶劣情况"的口径。`await asyncio.sleep(0)` 确保每个协程先跑到就位点再发令。
- **单请求耗时** = 各协程内 create 发出 → 返回（`perf_counter` 打点），互不包含别人的等待。
- **模板直拉**：全部协程传同一个模板 ID，平台按当前模板状态起台（有热池时命中热池）。
- **快照引用**：每台传 `模板ID:快照ID` 复合串，平台按该快照还原。引用数 < count 时**循环复用**（`refs[i % len(ids)]`）——52 个快照拉 50 台 = 前 50 个各 1 台；1 个快照拉 50 台 = 同源 50 路。

### 着重测试点

- 直拉 vs 快照引用的 p50 / 尾部（p99、max）差距——快照还原比热池直拉重多少
- 同源循环（1 快照 × N） vs 多快照分散（N 快照 × 1）的 stddev 与尾部——同源还原是否出现"楼梯"（后端串行还原带宽）
- 瞬时并发上限：逐步加 count（3 → 50 → 100），看成功率是否掉、p99 是否陡增

### 两者必须对照跑（11-23 实测，bb468965，各 50 台）

- 模板直拉 50：p50 0.585 / p95 0.942 / p99 1.090 / max 1.104，stddev 0.143，吞吐 43.8 个/s（尾部 3 台 1.0–1.1s）
- 52 快照各拉 1（50 台）：p50 0.390 / p95 0.419 / p99 0.420，stddev 0.021，吞吐 109.8 个/s
- **多快照分散全面优于同源/直拉**：p50 快 1.5×、离散 1/7、吞吐 2.5×——分散快照零互相拖拽

### 输出标识

- 直拉：`来源: 模板 <模板ID>`
- 快照：`来源: 快照引用 x52（循环复用至 50 台）`——x 后是去重后的引用数，一眼区分"多快照分散"还是"同源循环"

## 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--template` | 92db8659…（env `TEMPLATE_ID`） | 模板直拉模式 |
| `--snapshots` | 无 | 快照引用，逗号分隔或 `@snapshots.txt`；不足 count 自动循环复用 |
| `--count` | 50（env `COUNT`） | 并发数量 |
| `--sla` | 2.0 | 达标阈值（秒），统计达标率（仅成功样本） |
| `--bin` | 0.5 | 直方图桶宽（秒） |
| `--timeout` | 60 | 沙箱 TTL 存活时长（秒，到期平台自动回收；**--keep 也只能活这么久**，要留活就调大，如 3600） |
| `--keep` | 关 | 测完不销毁（默认统一 kill） |
| `--csv` | 时间戳文件 | 明细落盘路径（`burst_create_<时间戳>.csv`，utf-8-sig 带 BOM，Excel 直开不乱码） |

## 输出解读

- **成功率 / 吞吐**：并发 N 台成功几台；吞吐 = 成功数 ÷ 总墙钟（发令 → 全部返回，含最慢一台的尾巴）
- **时延分位数**（仅成功样本）：p50 = 中位交付体验，p95/p99 = 长尾，达标率 = SLA 视角（`<= sla` 的成功样本占比）
- **端到端** = 最早发出 → 最晚返回 ≈ 最慢一台；与吞吐同源（墙钟含排队尾部）
- **直方图**：双峰 = 热池台 + 冷启动台混合；右尾拖长 = 后端排队
- CSV 列：`idx, ref, ok, send_s, ret_s, latency_s, sandbox_id, error`（`send_s/ret_s` 相对发令时刻，可复算任意口径）

## 统计原理（为什么这样测才"精准"）

**测什么**：每个 create 一个独立计时窗口——协程内 SDK 调用发出前打点、返回后打点。窗口内零打印、零额外网络调用，测到的就是这一次 create 在控制面的端到端执行时间。

1. **发令枪对齐**：所有协程先就位再同时齐发（`asyncio.Event`），消除"协程启动错峰"对分布的人为展宽——读数分布全部来自平台侧，不是客户端排队。
2. **失败样本不计入时延分布**：异常返回只进失败明细（ref + 错误串）和成功率分母，不用假时延污染分位数。
3. **分位数 = 线性插值**（与 `numpy.percentile` 默认一致），小样本（冒烟 n=3）也有可读的 p50/p95，不是只取次序统计量。
4. **端到端 ≠ max(单请求)**：端到端 = max(所有返回) − min(所有发出)，即最早发令到最后一台交付的真实墙钟；吞吐用同一墙钟做分母，两者口径自洽。
5. **同轮只测一种来源**：直拉、多快照分散、同源循环分开跑（同一时段、同一区域）再对照，避免跨时段平台负载差异混进结论（同一模板 bb468965 直拉 50 台，11-23 p99 1.09s、11-25 p99 1.64s——隔两天尾部差 50%，见"实测基线"）。

## 实测基线（cn-southwest-2）

- **热池机制（11-05）**：create 前 20s 恒定预热，**30 并发打不空热池**，交付 p50 ≈ 0.86s；热池单台 create API ≈ 0.11–0.48s（首台偏高属正常）；冷启动（新模板首发）明显更高，直方图右尾可见
- **引用拉起真机验证（11-11）**：1 引用 × 50 台 50/50（p50 0.584s）；52 引用 × 各 1 台 52/52（p50 0.552s，stddev 0.017s）
- **直拉 vs 多快照对照（11-23，bb468965 = template-swe-50snapshot，52 ready 快照）**：直拉 50 台 p50 0.585 / p99 1.090 / 吞吐 43.8 个/s；52 快照各 1 台 p50 0.390 / p99 0.420 / 吞吐 109.8 个/s——多快照分散 p50 快 1.5×、离散 1/7、吞吐 2.5×
- **同模板跨日波动（11-25，bb468965 直拉 50 台）**：p50 0.881 / p95 1.449 / p99 1.637 / max 1.683，stddev 0.217——同模板隔两天尾部长 ~50%，跨日对比要注明时段
- **100 台瞬时并发（11-25，15d70ed3 直拉）**：100/100 全成功，p50 0.615 / p95 0.775 / p99 0.799 / max 0.809，stddev 0.065，吞吐 117.2 个/s——瞬时并发翻倍吞吐不降反升（平台侧排队未成为瓶颈）
- 快照清单会变：11-23 盘点 bb468965 有 52 ready；11-28 盘点 cf2b2405 只 1 枚——引用文件是盘点当时的快照集，跨天复用前重新 `snapshot_probe.py`

## 坑

1. **域名必须是 `agentsandbox.`**：`agentsphere.` 是平行后端，鉴权能过但模板 404
2. **模板 c4bf4922 已不可建**：现行正典 92db8659（pilotdeck）、f6c0b17f（chromium watcher 版）；实测还用过 bb468965（template-swe-50snapshot）、15d70ed3
3. **快照引用格式**：要拼成 `模板ID:快照ID` 复合串再传（如 `bb468965-…:40ad37f4-…`）——SDK `create_snapshot` 返回的 snapshot_id 天然就是这个格式；**平台侧发的裸快照 UUID 直接传会 404 template not found**（11-11 实测：裸 ID 3/3 失败，复合格式 50 台全通）
4. **并发规模**：单进程 asyncio 实测 50 正常、100 台 100/100（11-25）；要更大规模分波跑多次，先 `--count 3` 冒烟
5. **测完必清理**：默认统一 kill；`--keep` 留的台靠平台 TTL 回收，压测前确认账号配额
6. **换区域**：三件套整体换（如 cn-north-4 的 URL + 网关 + 该区域 key），模板 ID 不跨区通用
7. **快照管理 API 现状（11-11 实测）**：SDK 的 `list_snapshots`/`create_snapshot`（GET/POST /snapshots…）在本网关**未发布**——现做/盘点团队级快照不可用；但 **`GET /templates/{模板ID}` 已发布**，响应体 `builds[]` 就是该模板全部快照（buildID+status+规格），`snapshot_probe.py` 用它盘点并把 `模板ID:buildID` 引用写到 `snapshots_found.txt`
8. **沙箱清单接口已发布（11-11 探明）**：`GET /v2/sandboxes` 必须**带必填参数 `?limit=N`**（不带则 400 `AgentSphere.0208` Limit required），返回运行中沙箱清单（sandboxID/templateID/规格/state/endAt/onTimeout）——盘点 `--keep` 残留台、配额审计用。三接口鉴权头统一 `X-API-KEY`；POST /sandboxes payload 用 camelCase `{"templateID":…,"timeout":…}`
9. **`--timeout` 默认只有 60s，`--keep` 也救不了**：timeout 是 create 时传给平台的沙箱 TTL，到期平台自动回收；测完想留台观察（如配合 lifecycle-ops 的后续操作），必须显式 `--timeout 3600` 之类的值
10. **引用文件有时效**：`snapshots_found.txt` 是盘点那一刻的 ready 快照集，平台侧快照会新增/失效（11-23 的 52 枚清单到 11-28 已对不上当前状态）——跨天/跨轮复用前重新 `snapshot_probe.py` 盘点
11. **PowerShell 里 `@文件` 必须带引号**：`--snapshots "@snapshots_found.txt"`，不带引号会被 PowerShell 当数组展开语法吞掉

## 新模板/新环境接入清单（执行前逐项确认并声明）

| 必传项 | 传法 | 不传时的默认（执行时标注【默认】） |
|---|---|---|
| 模板 ID | `--template <ID>` 或 env `TEMPLATE_ID` | 92db8659…（pilotdeck） |
| 区域三件套 | env `E2B_API_URL` / `E2B_SANDBOX_URL` / `E2B_API_KEY` | cn-southwest-2 + 用户级 E2B_API_KEY |
| SLA 阈值 | `--sla <秒>` | 2.0 |
| 留台时长 | `--timeout <秒>` | 60（`--keep` 想留台必须显式调大） |

硬规则：
- **模板 ID 不跨区**——换区域必须连三件套整体换，只换 ID 必 404
- **新模板首发无热池**——首轮 create 是冷启动，不能拿热池基线（p50≈0.86s）评判；先 `--count 3` 冒烟看量级
- 快照路线换新模板：先用 `snapshot_probe.py --template <新模板>` 盘点快照拿到引用（现做快照的 API 未发布，快照 ID 由平台侧提供），再并发拉起

## 测试人员速查

| 你要测什么 | 命令 |
|---|---|
| 模板下有多少快照、ID 是什么 | `snapshot_probe.py --template <ID>`（产出 snapshots_found.txt） |
| 平台瞬时并发容量 | `burst_create.py --count 50`（模板直拉）；上量 `--count 100` |
| 快照恢复交付速度 | `burst_create.py --snapshots @snapshots_found.txt --count 50` |
| 1 个快照拉多台 / N 个快照并发拉起 | `burst_create.py --snapshots 模板ID:快照ID --count 50` / `--snapshots 模板ID:快照ID1,模板ID:快照ID2 --count 50`（引用必须复合格式，见"坑"3；不足自动循环复用） |
| 多快照分散 vs 同源循环对比 | 同一时段分开跑两种 `--snapshots` 形态再对照 p50/p99/stddev（见"机制差异"节） |
| SLA 达标率报告 | 加 `--sla 2.0`，看"达标率"行 + CSV |
| 测完留台继续用 | `--keep --timeout 3600`（不调 timeout 只活 60s，见"坑"9） |
