# Agent EVS 存储模板 —— 文档梳理与测试场景设计

> 依据：用户提供《创建存储模板 / 步骤4 填写存储配置》技术文档 + 2026-12-21/22 实测经验
> 目标：系统性找出 Agent EVS 云硬盘在创建、挂载、复用、回收、生命周期中的潜在 bug

---

## 一、文档要点梳理

### 1.1 存储模板参数（创建时定义）
| 参数 | 规则 |
|---|---|
| 模板名称 | 仅小写字母和数字；用于卷名 `${存储模板名称}-前缀-${reuse_key}` |
| 标签 | 键值对，最多 20 个，可按标签过滤 |
| 规格 | 1~32 GiB，按 1 GiB 步长递增 |
| 访问模式 | 云硬盘仅支持**单实例读写**（同一时间仅一个实例可挂载） |
| 回收策略 | **保留**：沙箱释放后派生卷保留，支持会话持久/复用；**删除**：沙箱释放后卷被删除，数据不可恢复 |
| 派生卷命名规则 | `${存储模板名称}-前缀-${reuse_key}`，总长 ≤128；前缀 ≤64，仅小写字母和数字 |

### 1.2 关联与运行时行为
- 将存储模板关联到**沙箱模板**后，基于该沙箱模板创建沙箱时，系统自动创建一块独立块存储数据盘（Agent EVS），挂载到沙箱内指定路径（**默认 `/workspace`**）。
- 创建沙箱时传入业务标识（如 sessionID，即 reuse_key）：
  - 同一标识的沙箱**再次创建**时，自动复用此前创建且处于**空闲状态**的数据盘，工作区数据延续。
- 回收策略决定沙箱释放后盘的保留/删除。
- 限制：
  1. 每个沙箱**最多挂载一块**数据盘；
  2. 沙箱**暂停后恢复**继续使用暂停前挂载的数据盘，**不支持更换**；
  3. 目前仅支持以 **root 用户**挂载数据盘。

### 1.3 从实测已知的机制（2026-12-21/22）
- 模板级挂载字段：`storageConfig.agentStorageMounts[] = {storageTemplateName, mountDir, readOnly, reuseKey}`；`reuseKey` 是**沙箱 create 时 metadata 的键名**（缺则 400 `metadata does not contain the key required by reuseKey: <key>`）。
- 运行时 `GET /sandboxes/{id}` 回显解析后的存储：`{agentStorageID, name: "<存储模板名>-<前缀>-<reuse_key值>", size, mountDir, readOnly}`。
- 同一 reuse_key 值再次创建会按派生卷名复用；若前次卷处于 `error` 状态，再创建 409 `agentStorage ... status error does not allow reuse`。
- 无盘模板 create 时传 `storageConfig.agentStorageMounts` → **201 静默忽略**（`GET storageConfig {}`、沙箱无 `vdc`）。

---

## 二、已有疑点 / 优先验证的 Bug 候选

| # | 现象 | 疑点 / 待验证 |
|---|---|---|
| Q1 | 无盘模板 + create 时传 `storageConfig.agentStorageMounts` → 201 但无盘 | 文档只说“关联到模板后自动挂”，若产品宣称支持 create 时挂盘则可能是缺陷；至少缺参数校验/提示（静默忽略） |
| Q2 | 50 快照各 1 台 EVS volley 首轮 resume 49 台 `500 NA.40400 activate sandbox on Agent: NA`，之后该批派生盘变 error、同 reuse_key 重建 409 | 并发 resume 是否稳定性缺陷；resume 失败后盘状态未回滚/未释放，是否资源泄漏 |
| Q3 | 派生卷名 `10datastorge-meituan-volley-30` vs 模板 build 中 `storageTemplateName:"10datastorge"`，但另一带盘模板运行态显示 `30datastorge-...` | 存储模板名称与运行态卷名/规格是否一致，是否存在名称/前缀错配 |
| Q4 | 同 reuse_key 并发创建 | 单实例读写约束下是否会出现两台同时挂同一盘（数据损坏）或错误复用 |
| Q5 | 回收策略=删除时，kill 后立即同 reuse_key 再创建 | 是否可能拿到尚未删除的旧盘（数据泄露）；删除异步失败是否残留 |
| Q6 | 回收策略=保留 + 不同沙箱模板同 reuse_key | 旧盘是否会被跨模板复用/挂载失败/覆盖 |
| Q7 | pause 并发 50 偶发 429 `too many inflight pausing`（无盘/有盘都出现过） | 限流阈值下盘是否处于中间态，后续 resume/复用是否正常 |
| Q8 | 默认挂载点文档写 `/workspace`，我们配置用 `/mnt` 正常 | 不传 mountDir 时默认是否 `/workspace`；`/workspace` 是否允许/是目录还是挂载点 |

---

## 三、测试场景设计

### A. 基础功能：存储模板关联与创建挂载

| ID | 场景 | 步骤 | 预期 / 关注点 |
|---|---|---|---|
| A1 | 关联后自动挂盘（默认挂载点） | 建存储模板（如 10GiB/保留/prefix=abc），关联到模板 → create 1 台（metadata reuseKey=test1）→ `lsblk`、`df -hT`、`findmnt` | 自动出现 10G 盘，挂载点 = 默认（文档 `/workspace`）；检查是否符文档、有无 `/workspace` 目录 |
| A2 | 自定义挂载点边界 | mountDir 分别 `/workspace`、`/mnt`、`/data`、`/tmp/x`、`/home/x`、`/root/x`、`/etc/x`、相对路径、含 `..`、空 | 合法点可挂；非法应明确 400；观察是否出现“挂到系统盘覆盖目录” |
| A3 | root 挂载/非 root 访问 | 盘上写文件属主 root；沙箱内用非 root 用户（或 `su nobody`）读/写 `/mnt`、`/workspace` | 文档仅 root 挂载；确认挂载是否存在、非 root 权限行为符合预期 |
| A4 | reuse_key metadata 校验 | create 时：不传 reuseKey 键 / 空值 / 只有其它 key / 传多个 key / 值含大写、中文、空格、`/`、长度 1/63/64/128/129/4096 | 缺失/非法应有清晰 400；观察是否静默接受导致卷名非法或截断冲突 |
| A5 | 无盘模板 create 时挂盘（文档外行为） | 旧无盘快照 + `storageConfig.agentStorageMounts`（v1/v2；含 metadata） | 已知 201 忽略；记录为“未支持/静默忽略”缺陷候选；检查是否影响后续挂载 |
| A6 | 模板更新/多 build 的存储继承 | 同一模板 old build 无盘、new build 有盘（不同存储模板/挂载点）：分别用 `模板:old`、`模板:new`、`模板`（默认最新）create | old 无盘、new 有盘、互不串；换存储模板后旧快照是否仍用旧配置 |
| A7 | 每沙箱最多 1 盘 | 模板已关联盘时：create 再传第二个 `agentStorageMounts`（2 项 / 1 项）；或关联两个存储模板 | 应拒绝或只保留模板盘；排查是否挂 2 块、覆盖挂载点 |
| A8 | 规格边界 1~32GiB | 存储模板 1GiB、32GiB、0、33、-1、1.5、非数字；建沙箱后 `lsblk`/`df` 实际大小 | 1/32 成功且块设备大小正确；越界明确报错；检查 df 可用容量与规格换算 |
| A9 | 卷命名规则边界 | prefix：1/63/64/65 字符、大写、中文、符号、纯数字；reuse_key 长值使总名=128/129 | 合法通过且卷名符合 `${模板名}-${prefix}-${reuse_key}`；超长/非法字符应报错而非截断/碰撞 |

### B. reuse_key 复用与回收策略

| ID | 场景 | 步骤 | 预期 / 关注点 |
|---|---|---|---|
| B1 | 保留策略：同 key 复用数据延续 | 策略=保留 → create(key=k1) → 写 `/mnt/marker` → kill → 等 1~5s → create(k1) → 读 marker、比对 `vdc`/盘 ID | **数据仍在**、复用同一空闲盘、不重新格式化；记录 kill→create 间隔与耗时 |
| B2 | 删除策略：沙箱释放即删盘 | 策略=删除 → create(k1) → 写 marker → kill → 等 1~5s → create(k1) → 查 marker、盘大小/是否新盘 | **marker 不存在**（新空盘）；旧盘删除；无数据泄露 |
| B3 | 不同 key 隔离 | 保留策略：create(k1) 写数据；create(k2) 同时/先后 → 看两块盘/两个盘名、数据互不可见 | 各自独立盘，k2 看不到 k1 数据 |
| B4 | 单实例读写（同 key 并发/运行中） | k1 运行中再 create(k1)（并发 2 台、再串行 1 台）；观察返回/挂载/两实例各自写文件 | 第二台应失败/排队/明确提示“占用”；若两台都成功且同盘 → **严重 bug**（双写损坏） |
| B5 | kill→同 key 立即重建竞态 | k1 create→写→kill→0ms/100ms/1s/5s 后 create(k1)，循环 20 次 | 不应 500/挂空盘/挂旧盘；记录失败率与状态转换 |
| B6 | 保留盘跨模板/跨镜像复用 | 保留策略：模板 A 用 k1 写数据 → kill → 用模板 B（不同镜像/挂载点）同 k1 create | 验证是否允许复用、挂载点/数据是否正常或明确报错；排查跨模板错挂 |
| B7 | 删除策略后的空闲盘状态 | 策略=删除 → create(k1)→kill；同时/稍后 create(k1) 多次 | 不应复用已被策略标记删除的旧盘；确认不出现“读到上次数据” |
| B8 | 失败/错误状态的盘 | resume 失败或 create 中断后，同 reuse_key 重试；观察 409 `status error does not allow reuse` | 失败盘是否有自动恢复/清理机制；是否永久占用配额 |
| B9 | 保留策略数据一致性 | 写大文件（如 100MB+校验和）→ kill → 同 key 重建 → 校验 sha256 | 数据完整；不丢块/不串盘 |
| B10 | 存储模板删除/改名（若控制台支持） | 存在运行/保留盘时删除或改名存储模板再 create | 行为明确（拒绝/旧盘仍可复用/报错），无悬空引用 |

### C. 暂停 / 恢复 / 生命周期

| ID | 场景 | 步骤 | 预期 / 关注点 |
|---|---|---|---|
| C1 | pause→resume 盘与数据保留 | create(k1) 写 marker → pause → resume(connect) → 读 marker、`lsblk`、盘 ID | 同一块盘、数据仍在、无需重挂；文档“继续使用原盘不支持更换” |
| C2 | 并发 pause/resume（50 台） | 单快照 50 台 / 50 快照各 1 台，volley 50：create→echo→pause→resume→echo→kill | 已知多快照首轮曾 49/50 resume 500 `NA.40400`；测复现率、失败盘状态、是否泄漏/变 error |
| C3 | resume 时尝试换盘 | pause 后，connect 时改 metadata/新 storageConfig 想换盘 | 文档称不支持；验证仍挂旧盘、无第二块盘、无数据丢失；异常输入是否报错 |
| C4 | pause 期间盘访问隔离 | pause 后尝试从另一台同 key create 挂该盘 | 暂停中的盘不应被别的沙箱挂载（单实例）；确认是否允许抢占用 |
| C5 | 自动超时（TTL）与回收策略 | create(timeout=60, on_timeout=kill/pause) → 等到期 → 按策略检查盘：保留则同 key 可复用数据；删除则新空盘 | 到期动作对盘回收策略生效；残留时间符合预期 |
| C6 | 生命周期失败后的盘状态 | 注入 pause 429、resume 失败、kill 失败重试；检查盘状态与同 key 重建 | 失败路径盘不泄漏、不卡死、状态清晰；重点验证 Q2 |
| C7 | 反复 pause/resume 稳定性 | 同一台循环 pause/resume 20 次，每次写 marker 再校验 | 数据/盘身份稳定，无重新格式化或盘切换 |

### D. 并发、性能、配额

| ID | 场景 | 步骤 | 预期 / 关注点 |
|---|---|---|---|
| D1 | volley 50 单/多快照（带盘） | `--count 50 --mode volley --skip-ttl --metadata "<reuseKey>=volley-<ts>-{idx}"`，单 EVS 快照 vs 50 EVS 快照各 1 台 | 对比 create/create_verify/pause/resume_verify/kill 分位；记录失败率（已有基线：单 create p50 1.12、多 1.07） |
| D2 | 并发规模阶梯 | 带盘 volley/load 20→50→100→200；每台唯一 reuse_key | 观察 EVS 创建瓶颈/限流/全失败阈值、耗时增长、盘泄漏 |
| D3 | 同 reuse_key 50 并发 | 50 台同一 metadata 值同时 create | 单实例约束：最多 1 台成功？其他明确报错？**若多台成功=严重 bug** |
| D4 | 50 唯一 key 并发 + 即时复用 | 50 台唯一 key create→写 marker→kill→立即同 50 key 再 create | 全部复用成功/数据在（保留策略），无 409/500 竞态 |
| D5 | 长稳/泄漏 | 循环 create/kill 200~300 台（保留 vs 删除各一轮），随机 pause/resume | 检查盘数量不泄漏（保留策略按预期保留；删除策略无残留）；无错误盘堆积 |
| D6 | 大盘压力/IO | 32GiB 盘 dd 写满、fio 并发、kill 时仍有 IO | ENOSPC 正常、不写穿到系统盘、kill 不挂起 |

### E. 数据、安全、边界

| ID | 场景 | 步骤 | 预期 / 关注点 |
|---|---|---|---|
| E1 | 写满盘 | 1GiB 盘 `dd` 写超容量；同时检查 `/` 系统盘使用率 | 只报 ENOSPC，系统盘不受影响；不损坏系统盘 |
| E2 | 隔离性 | 两个不同 key 沙箱互看挂载点/设备；保留盘与删除盘交叉 | 不能互读/互写；盘名/agentStorageID 不串 |
| E3 | 挂载点路径安全 | mountDir `/mnt` 与 `/workspace` 共存；检查 `/workspace` 是实挂载还是软链；尝试 `/etc`、`/bin` | 不应覆盖系统关键目录；默认挂载点行为符合文档 |
| E4 | 快照引用组合 | 带盘模板的 50 快照各 1 台（已有清单）+ 无盘旧快照对照 | 新区快照都带盘；旧快照保持无盘；不串配置 |
| E5 | 权限逃逸 | 沙箱 root 尝试 `umount`、`mksquashfs`、改盘、挂载其他盘；非 root 用户访问 | 评估平台承诺边界（VM root 默认高权限）；记录非 root 挂载限制是否生效 |
| E6 | 特殊字符/注入 | reuse_key 含 `..`、`/`、`;`、超长、`%00` 等 | 拒绝/安全处理；不能导致路径穿越或名称注入 |

---

## 四、优先级建议（先跑最易出 bug 的）

**P0（先做，1~2 轮内能出结论）**
- B1 保留复用数据延续、B2 删除策略新空盘、B4 同 key 并发单实例、B5 kill→立即重建竞态
- C1 pause→resume 数据/盘一致、C2 50 并发 resume 复现、C3 resume 换盘尝试
- A1 默认挂载点 /workspace、A6 新旧 build 存储继承、A7 多盘校验、A9 命名边界
- D1 带盘 volley 50 对比（已有基线，可重复校准）、D3 同 key 50 并发

**P1**
- A2/A3/A4/A8、B3/B6/B7/B8/B9、C4/C5/C6/C7、D2/D4、E1/E2/E3

**P2（长稳/破坏性/成本高）**
- B10 存储模板删除改名、D5 长稳泄漏、D6 IO 压满、E5 权限边界、E6 注入

---

## 五、建议的记录字段（每场景）

- 环境：模板ID:buildID、存储模板名/规格/回收策略/前缀/mountDir、metadata、时间戳
- 沙箱：sandboxID、create 耗时、`lsblk`（vdc 大小）、`findmnt /mnt|/workspace`、`df -hT`
- 关联：`GET /sandboxes/{id}` 的 `storageConfig{agentStorageID,name,size,mountDir,readOnly}` 与 `metadata`
- 数据验证：marker 文件 sha256 / 是否残留
- 失败：HTTP 状态码、error_code/message、request_id（`GET /sandboxes` 或 SDK 异常包装）
- 结论：通过 / 不符合文档 / 待确认（标注 bug 候选编号 Qn）

> 备注：当前已具备工具 `lifecycle_ops_bench.py`（支持 `--metadata` 及 `{idx}` 占位、volley/load 等）与 `snapshots_issues_accept_evs_1221.txt`（50 个带盘快照）、`snapshots_issues_accept_1221.txt`（50 个无盘快照）、单 EVS 快照 `50f792a8…:6b1325e6…`；新增存储模板/关联模板需通过控制台或继续探测未公开 API。

---

## 六、P0 执行结果（2026-12-22）

> 环境：cn-north-4，网关 agent-gateway-xzh；带盘单快照 `50f792a8-08ae-404f-b287-1b3b126c258d:6b1325e6-0a35-41c1-bd1e-d5fb43c3d48d`（reuseKey=`issues-single-1221`，10GiB，挂 `/mnt`）；原始结果 JSON：`p0_results_1222.json` / `p0_more_results_1222.json`，日志/报告见归档目录。
> 说明：A5（无盘模板 create 时挂盘）按用户确认“目前不支持”跳过，历史证据已记录在 Q1。

### 6.1 结果总表

| ID | 场景 | 结果 | 判定 |
|---|---|---|---|
| A1 | 默认挂载点（不传 mountDir） | `agentStorageMounts` 不传 `mountDir` 可构建成功（~108s），create 后 `storageConfig.mountDir="/workspace"`；沙箱内 `vdc 10G ext4` 挂在 `/workspace`（df 9.7G），`/mnt` 未挂载 | ✅ 通过（与文档“默认 /workspace”一致） |
| A6 | 新旧 build 存储继承 | 旧 build `ef1f11b8…`（无盘）+ metadata → 无盘 `storageConfig {}`；新 build `6b1325e6…` 不带 metadata → 400 `metadata does not contain the key required by reuseKey: issues-single-1221`；新 build + metadata → `vdc 10G /mnt`；仅模板 ID（最新 build）+ metadata → `vdc 10G /mnt` | ✅ 通过 |
| A7 | 每沙箱最多 1 盘 | 模板 build 传 2 个 `agentStorageMounts` → Start 直接 400 `AgentSphere.0201 storageConfig.agentStorageMounts count must not exceed 1, got 2`（构建期校验） | ✅ 通过 |
| A9 | 卷命名规则边界 | 普通值通过，派生名 `10datastorge-meituan-<value>`；大写/斜杠/`../`/空格/中文 → 400 `derived agent storage name is invalid: must match volume name rules "^[a-z0-9][a-z0-9-]*[a-z0-9]$|^[a-z0-9]$"`；len=107 通过（派生总长 128）；len=108 → 400 `derived volume name must be no more than 128 characters, got 129`；空值 → 400 `metadata does not contain the key required by reuseKey: issues-single-1221` | ✅ 通过（前缀 ≤64 边界因无公开存储模板创建 API 未测） |
| B1 | 保留策略同 key 复用/数据延续 | 写 marker(sha `0ccbb4e8…`) → kill → 立即重建报 409 `status inbound does not allow reuse`；等待重试 **1.59s** 后成功，`agentStorageID`/name 相同，marker 内容与 sha 完全一致（数据延续） | ✅ 通过（当前存储模板策略=保留）；⚠ 观测：kill 后盘需 ~1.5s 从 `inbound` 转 `available`，立即重建会 409 |
| B2 | 删除策略新空盘 | 当前唯一可用存储模板 `10datastorge` 实测为“保留”；公开 API 无存储模板创建/查询接口，无法测“删除”策略 | ⏸ 阻塞（需控制台新建删除策略存储模板后补测） |
| B4 | 同 key 运行中再创建（单实例） | 运行中同 key 第二次 create → 409 `agentStorage 10datastorge-meituan-p0-b4-… status inbound does not allow reuse, only an available derived storage can be reused` | ✅ 通过（单实例约束生效） |
| B5 | kill→立即同 key 重建竞态 | 10 轮循环：每次 kill 后立即 create 均 409 `status inbound does not allow reuse`（未出现 500/挂错盘/双盘）；单独测释放延迟 1.56s 后即可复用（同一 `agentStorageID`） | ⚠ 行为确认：立即重建必 409，等待约 1.6s 后成功；非数据损坏，属释放异步窗口（建议文档写明“空闲”切换延迟） |
| C1 | pause→resume 盘/数据一致 | pause 0.48s（state=paused）→ connect 0.798s；resume 前后 `agentStorageID`/name 相同、`vdc 10G /mnt` 相同、文件 sha 一致（`4ac3e07e…`）、resume 后追加写入成功 | ✅ 通过 |
| C2 | 50 并发 pause/resume 复现 | ① 12-21 20:47:08 多 EVS 快照首轮：resume 1/50，49 台 500 `NA.40400 activate sandbox on Agent: NA`；失败后该批盘变 `error`，同 metadata 再创建 49/50 报 409 `status error does not allow reuse`；② 换全新 metadata 值 12-21 20:49:54：50/50 全成功；③ 12-22 09:11:29 多 EVS 复测：50/50 成功；④ 单 EVS 快照 12-21 20:46:30 与 12-22 09:15:13：resume 均 50/50 成功 | ⚠ 偶发平台侧缺陷（首次 49/50 失败，后续 3 次未复现）；⚠ 失败后盘进入 error 不可复用，需清理/回滚 |
| C3 | resume 时尝试换盘 | raw `POST /sandboxes/{id}/connect` 带 `metadata` 改名 + `storageConfig.agentStorageMounts`（mountDir `/data`）→ 201，但 metadata 未变、storageConfig 未变（同 `agentStorageID`/name、`/mnt`）、marker 可读、`/data` 无挂载 | ✅ 通过（不支持更换，参数被忽略） |
| D1 | 带盘 volley 50 单/多快照 | 单 EVS 快照（09:15:13，metadata `volley3-1222091512-{idx}`）：create 50/50 1.294s，create p50 1.12/p90 1.22，create_verify 2.43/2.53/max 2.64，pause 49/50(1×429) 0.79/0.91，resume 50/50 1.24/1.73，resume_verify 1.54/1.93，kill 50/50 0.22/0.32，总 9s；多 EVS 50 快照（09:11:29，`volley3-1222091128-{idx}`）：create 50/50 1.904s，create p50 1.07/p90 1.17，create_verify 2.19/3.17/max 4.87，pause 50/50 0.75/0.83，resume 50/50 0.99/1.18，resume_verify 1.64/1.89，kill 50/50 0.22/0.32，总 11s | ✅ 完成（数据已归档） |
| D3 | 同 reuse_key 50 并发 | 50 台同一 metadata 值 volley create：**1/50 成功**，49 台 409：47 台 `status creating does not allow reuse...`，2 台 `failed to persist derived agent storage: agentStorage <uuid> already exists`（内部竞态文案）；唯一成功台后续 pause/resume/kill 正常 | ✅ 单实例保护生效；⚠ 小观察：2 条错误为内部持久化竞态文案而非友好“占用中” |

### 6.2 本次暴露/确认的 Bug 候选更新

| # | 状态 | 说明 |
|---|---|---|
| Q1 | 已确认（按用户口径跳过） | 无盘模板 create 时传 `storageConfig.agentStorageMounts` → 201 静默忽略、`storageConfig {}`、无 vdc；文档本身只描述模板关联，平台不支持 create 时挂盘 |
| Q2 | 偶发，未复现 | 多 EVS 快照 50 并发 resume 一次 49/50 报 500 `NA.40400 activate sandbox on Agent: NA`；失败后盘变 `error` 且 409 不可复用（需平台清理）。后续 3 轮 50 并发 resume 全部成功 |
| Q3 | 待 P1 | 存储模板名称/前缀/大小映射（观测派生名 `10datastorge-meituan-<reuse_key>`，size=10）与另一租户模板 `30datastorge-...` 的命名对应需控制台核对 |
| Q4 | P0 通过 | 单实例读写约束在运行中/并发 50 同 key 下生效（仅 1 台成功，其余 409）；无同盘双挂 |
| Q5 | 阻塞 | 删除策略需控制台新建存储模板后补测（B2/B7） |
| Q6 | 待 P1 | 保留盘跨沙箱模板复用（B6） |
| Q7 | P0 观测 | pause 50 并发偶发 1×429 `RateLimitException`（单快照 EVS 两轮、无盘轮均出现过）；有盘失败台后续无异常，盘状态正常 |
| Q8 | 已确认 | 默认挂载点确为 `/workspace`（A1），`/workspace` 为 autofs 上的 ext4 挂载；自定义 `/mnt` 正常；文档一致 |

### 6.3 新发现的行为点（建议写进文档/与研发确认）

1. **数据盘释放延迟**：`kill` 返回后约 1.5~1.6s 内，同 `reuse_key` 立即 create 会 409 `status inbound does not allow reuse`；等待约 1.6s 后才变为可复用（同一 `agentStorageID`）。是否属于预期“异步释放窗口”需确认；若业务会 kill 后立即重建，需文档说明或平台侧支持等待/重试。
2. **盘状态机**：观测到 `creating`、`inbound`、`available`（错误信息提到）、`error`；`resume` 大面失败或 `pause` 失败后盘可能落 `error` 且同 `reuse_key` 永久 409 `status error does not allow reuse`（需平台自动回收/支持清理）。
3. **同 key 并发错误文案不统一**：47 台返回业务态 409 `status creating does not allow reuse...`，2 台返回内部竞争 409 `failed to persist derived agent storage: agentStorage <id> already exists`——结果正确但文案暴露内部实现，建议平台统一。
4. **reuse_key 校验**：不强校验 lowercase 前置，而是派生卷名按 `^[a-z0-9][a-z0-9-]*[a-z0-9]$|^[a-z0-9]$`、总长 ≤128 校验；报错清晰；空字符串按缺失处理（400）。

---

## 七、P1 执行结果（2026-12-22）

> 原始结果：`p1_results_a_1222.json`、`p1_results_b_1222.json`、`p1_a2_recheck_1222.json`、`p1_d4_results_1222.json`、`p1_c6_results_1222.json`；归档目录 `Desktop\问题单验收\P1结果_20261222\`。
> 复用 key 说明：单快照 EVS build 元数据键 `issues-single-1221`，多快照 EVS 元数据键 `issues-accept-1221`。

| ID | 场景 | 结果 | 判定 |
|---|---|---|---|
| A2 | mountDir 边界 | `/mnt/../etc` → 400 `mount_dir must be a clean path without '.', '..' or redundant '/', got "/mnt/../etc"`；相对路径 `mnt` → 400 `mount_dir must be an absolute path starting with /, got "mnt"`；空 `""` 接受并默认 `/workspace`；`/root/x`、`/etc/x`、`/aio/x`、`/tmp/p1dir`、`/data` 均 **202 构建 ready**，创建沙箱后 `vdc 10G ext4` 实际挂到对应路径（含 `/etc/x`、`/root/x`、`/aio/x`），写入成功 | ✅ 路径格式校验生效；⚠ 发现：**无允许目录白名单**，可挂到任意绝对路径（含 `/etc`、`/root` 下），与 SFS/OBS 的 `/home /mnt /data /tmp` 限制不一致，需确认是否安全预期 |
| A3 | root/非 root 访问 | `/mnt` 属主 `root:root 755`（autofs sandbox-disk）；root 写入 OK；`nobody` 可 `ls /mnt` 但 `touch /mnt/nobody.txt` → `Permission denied`（exit 2）；`commands.run(user="nobody")` 可执行（uid 65534） | ✅ 仅 root 挂载；非 root 只读/不可写，符合权限模型 |
| A4 | reuse_key / metadata 校验 | 不传 metadata、`{}`、只传其它 key → 400 `metadata does not contain the key required by reuseKey: issues-single-1221`；单字符 `"1"` → 成功；`"abc-"`（末尾连字符）→ 400 `derived agent storage name is invalid: must match volume name rules "^[a-z0-9][a-z0-9-]*[a-z0-9]$\|^[a-z0-9]$"`；**`"-abc"`（开头连字符）→ 成功**；`"a_b"` → 400 同上；len128 → 400 `derived volume name must be no more than 128 characters, got 149`；len4096 → 400 `got 4117`；同时带 reuseKey + 其它 metadata key → 成功 | ✅ 校验生效；⚠ 观察：规则作用于**完整派生名**而非 reuse_key 本身，开头 `-` 允许（`10datastorge-meituan--abc` 合法） |
| A8 | 规格 1/32GiB 边界 | 公开 API 无创建/查询存储模板接口；唯一模板 `10datastorge` 固定 10GiB（df 9.7G），无法构造 1GiB/32GiB/越界规格 | ⏸ 阻塞（需控制台新建规格存储模板） |
| B3/E2 | 不同 reuse_key 隔离 | 两个不同 key 沙箱：`agentStorageID`/卷名不同；各自只读到自己写入的 `secret.txt`（`a-secret-…` vs `b-secret-…`），无串盘 | ✅ 通过 |
| B6 | 保留盘跨沙箱模板复用 | 单快照模板（issues-single-1221，key `p0-b6-…`）写 `/mnt/cross.txt` → kill → 多快照 EVS 模板（issues-accept-1221，另一镜像/快照，metadata 键为 `issues-accept-1221`）用**相同 value** 创建：复用同一 `agentStorageID` (`1b1a1547-…`) 与卷名，读到 `cross-template-…` 文件 | ⚠ 行为确认/风险：同一 `storageTemplateName` + 同 reuse_key 值可**跨沙箱模板复用同一块盘**（数据跨模板可见）；需确认是否符合“同一业务标识全局复用”预期、是否存在租户内越权/串数据风险 |
| B7 | 删除策略后复用 | 无“删除”策略存储模板 | ⏸ 阻塞 |
| B8 | error 盘自动恢复 | 用 12-21 E1 失败盘的 key `volley-30` 在 12-22 09:42 重试 → 仍 409 `agentStorage 10datastorge-meituan-volley-30 status error does not allow reuse, only an available derived storage can be reused`（间隔约 13h 不恢复） | ❌ 确认缺陷/限制：error 状态盘永久不可复用，无自动清理 |
| B9 | 100MB 数据一致性 | 写 100MB 文件（sha `8c648d3b…`，size 104857600）→ kill → 重建等待 5.5s（期间 5 次 409 inbound）成功 → sha/size 完全一致；同盘 id `9dcc7884-…` | ✅ 数据完整；⚠ 大文件后释放窗口观测 5.5s |
| C4 | pause 期间同 key 抢占 | paused 状态时同 key 再创建 → 409 `status inbound does not allow reuse`；原沙箱 resume 后 `paused-data` 完好可读 | ✅ 暂停中盘不可抢占 |
| C5 | TTL 到期 + 保留策略 | create(timeout=60)，t+64.2s GET 返回 404（自动销毁）；同 key 立即重建 0 错误成功（wait 0.0s），`agentStorageID` 同 (`e036411a-…`)，marker/sha 完全一致 | ✅ TTL 到期按保留策略保留，可复用且数据延续 |
| C6 | 生命周期失败注入（paused kill 补充） | paused 状态直接 `kill` → 成功；同 key 重建首次 409 inbound，1.53s 后成功，marker `paused-kill-…` 保留；E1/E2 的 resume 失败场景见 P0 | ✅ 基本通过；历史 resume 失败盘 error 不可复用问题见 E2/B8 |
| C7 | 反复 pause/resume 20 次 | 20/20 轮全部成功；`wc -l /mnt/c7.txt` 最终 20；每轮 `agentStorageID` 相同；无盘更换/无数据丢失 | ✅ 通过 |
| D2 | 并发阶梯（20 / 50 / 100 / 200） | 20 台 volley：create 20/20 1.158s、create p50 1.01/p90 1.11、create_verify 2.34/2.44、pause 20/20 0.57/0.61、resume 20/20 1.03/1.37、resume_verify 1.00/1.31、kill 20/20 0.13/0.14、总 7s；50 台已测（P0 D1）。 | ⚠ 部分完成：100/200 未跑——每台唯一 key 留下保留盘（已累计数百块），继续放量有配额/清理风险，需控制台清理后再测 |
| D4 | 50 唯一 key 并发 + 立即复用 | 阶段1 create 50/50（1.34s），marker 50/50，kill 0.36s；**立即并发重建 0/50 成功**（全部 409 `status inbound does not allow reuse`）；等 3s 重试 **50/50 成功**；marker 50/50 校验一致 | ✅ 并发创建正常；⚠ 观测：kill 后立即复用 100% 409，需等待释放窗口 |
| E1 | 写满 EVS 盘 | 10GiB EVS（df 9.7G）上 `fallocate -l 11G /mnt/huge` → `fallocate: fallocate failed: No space left on device` EXIT=1；df `/mnt` 变 9.7G/9.7G 100%（残留文件 10,384,322,560 B 占满剩余空间）；系统 `/` 前后不变（30G/9.1M/28G）；E2 跨 key 隔离见 B3 | ✅ 仅 EVS 报 ENOSPC，不写穿系统盘；⚠ 注：仅 10GiB 模板可测，未能测 1GiB 模板 |
| E3 | 挂载点安全 | 默认 `/mnt`：findmnt 显示 `/mnt sandbox-disk autofs`，`/workspace` 不存在（未配置时）；`/etc` `/root` `/usr` 等系统目录未被改动；沙箱内 root 可 `umount /mnt`（EXIT=0，之后 NOT_MOUNTED，目录仍可访问） | ✅ 常规隔离正常；⚠ 观测：root 可卸载数据盘（VM root 权限），结合 A2 任意路径挂载需确认安全边界 |

### 7.1 P1 新增报错/异常汇总

| 编号 | 原始报错 | 触发场景 | 性质 |
|---|---|---|---|
| P1-E1 | `400 storageConfig.agentStorageMounts[0].mount_dir must be a clean path without '.', '..' or redundant '/', got "/mnt/../etc"` | A2：mountDir 含 `..` | 参数校验（正常） |
| P1-E2 | `400 storageConfig.agentStorageMounts[0].mount_dir must be an absolute path starting with /, got "mnt"` | A2：mountDir 相对路径 | 参数校验（正常） |
| P1-E3 | 无报错：`/root/x` `/etc/x` `/aio/x` 被接受并真实挂载 10G vdc（ext4） | A2：mountDir 非白名单绝对路径 | ⚠ 潜在缺陷/安全风险：无目录白名单限制 |
| P1-E4 | 无报错：reuse_key 值 `-abc` 创建成功，派生卷名 `10datastorge-meituan--abc` | A4：reuse_key 以连字符开头 | ⚠ 观察：校验作用于完整卷名，非 reuse_key 本身 |
| P1-E5 | `409 agentStorage ... status inbound does not allow reuse, only an available derived storage can be reused`（D4 阶段2 50/50 台） | D4：kill 后立即并发重建 50 台 | 释放窗口（已知 E3；等 3s 全部成功） |
| P1-E6 | `409 agentStorage 10datastorge-meituan-volley-30 status error does not allow reuse...` | B8：E1 失败盘 13h 后重试 | 确认 error 盘永久不可复用（缺陷/限制） |
| P1-E7 | 无错误但行为：跨沙箱模板复用同一 `agentStorageID` 并读到另一模板写入的数据 | B6：不同沙箱模板 + 不同 metadata 键名 + 相同 value | ⚠ 需确认的安全/隔离边界 |
| P1-E8 | `fallocate: fallocate failed: No space left on device`（OS 层，非平台错误） | E1：10GiB 盘 fallocate 11G | 预期 ENOSPC |
