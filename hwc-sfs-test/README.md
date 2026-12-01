# hwc-sfs-test

华为云 SFS Turbo（高性能弹性文件服务）管理面 API 直连工具集。AK/SK 签名用官方
`huaweicloudsdkcore` 的通用 Signer（不需要服务专属 SDK 包——`huaweicloudsdksfs`
在 PyPI 上不存在），密钥只从环境变量读，不落盘。

## 前置

```bash
# 1) 依赖：Ubuntu 24.04 / Debian 12 直接 pip install 会被 PEP 668 拦住，用 venv
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
# 之后运行脚本都用 .venv/bin/python（或先 source .venv/bin/activate）

# 2) 密钥：必须 export，否则只是当前 shell 的普通变量，python 子进程读不到
export HWC_AK=<AccessKey>
export HWC_SK=<SecretKey>

# 验证 python 能读到（输出 True True 才算成功）
python3 -c "import os; print(bool(os.environ.get('HWC_AK')), bool(os.environ.get('HWC_SK')))"
```

环境变量的几种写法（按需选一种）：

```bash
# 让以后每次登录都生效：先写进 ~/.bashrc 再重新登录或 source
echo 'export HWC_AK=<AccessKey>' >> ~/.bashrc
echo 'export HWC_SK=<SecretKey>' >> ~/.bashrc
source ~/.bashrc

# 只给单条命令用，不影响当前 shell 里的其它设置
HWC_AK=<AccessKey> HWC_SK=<SecretKey> python -I create_haier_dirs.py /deeptest/demo

# SK 不回显、不进 shell history
read -rs HWC_SK && export HWC_SK
```

Windows 用 `setx`，只对之后新开的窗口生效：

```bat
setx HWC_AK <AccessKey>
setx HWC_SK <SecretKey>
```

注意：`HWC_AK=xxx` 单独写一行而不加 `export`，只存在于当前 shell，python 里会报
`KeyError: 'HWC_AK'`。

### 3) 每次测试前：确认/修改目标区域和盘名

脚本把目标写死在头部，默认是 `cn-north-4` / `sfs-turbo-sandbox-test`。换盘或换区测试前，
先改对应常量，否则会去操作默认那块盘：

| 脚本 | 要改的常量 |
|---|---|
| `create_haier_dirs.py` | `REGION`、`TARGET_NAME` |
| `delete_dirs.py` | `REGION`、`TARGET_NAME` |
| `probe_dirs.py` | `REGION`、`TARGET_NAME` |
| `discover2.py` | `REGIONS`（列表，可放多个区） |
| `show_share.py` | `REGION`；盘名可用命令行参数临时指定，不必改常量 |
| `e2e_fsdir.py` | `REGION`、`PID`、`SHARE`（写死 share_id，没有按名字查的逻辑） |
| `list_ecs.py` | `REGION`、`SFS_VPC`（用于标记与 SFS 同 VPC 的机器） |

share_id 不用填，除 `e2e_fsdir.py` 外都会按 `TARGET_NAME` 自动查。

## 脚本

| 脚本 | 用途 |
|---|---|
| `create_haier_dirs.py` | 创建目录（单个精确路径，或 `<前缀><起>..<前缀><止>` 批量；幂等，409 已存在=跳过） |
| `delete_dirs.py` | 删除目录（单个或批量；202=已受理异步删，404=本来就不存在） |
| `probe_dirs.py` | 按名字规律探测目录是否存在（ShowFsDir） |
| `discover2.py` | 盘点某区域的全部 SFS Turbo（名称/share_id/容量/VPC） |
| `show_share.py` | 查单个盘的详情（挂载点/VPC/子网/安全组），可带盘名参数 |
| `e2e_fsdir.py` | 单目录 建→重复建验 409→删 全流程自测 |
| `list_ecs.py` | 列区域全部 ECS 及所在 VPC（排查挂载网络问题时用） |

换盘/换区：改脚本头部的 `REGION` 和 `TARGET_NAME` 两个常量，share_id 自动查
（`show_share.py` 可用参数临时换盘名）。

## 常用命令

```bash
# 建一个精确路径（父目录自动递归创建；已存在返回 409，算成功）
python -I create_haier_dirs.py /deeptest/aaa/bbb/ccc

# 批量创建：<前缀><起>..<前缀><止>
python -I create_haier_dirs.py /deeptest/aaa/bbb/ccc/haier 1 10001

# 删除（异步受理，几秒后真正删完；先删子目录再删父目录）
python -I delete_dirs.py /deeptest/aaa/bbb/ccc
python -I delete_dirs.py /deeptest/aaa 1 3

# 探测目录是否存在（ShowFsDir 限流 25 次/分钟，自动 2.6s 节流；100 个约 5 分钟）
python -I probe_dirs.py /haier/test 1 100
python -I probe_dirs.py /haier/test5     # 单个

# 看某块盘的详情：挂载点 / VPC / 子网 / 安全组
python -I show_share.py                                  # 默认 sfs-turbo-sandbox-test
python -I show_share.py sfs-turbo-sandbox-test           # 指定盘名
# 挂载不通时对照 ECS 所在 VPC
python -I list_ecs.py

# 盘点当前区域的所有盘（名称 / share_id / 容量 / VPC）
python -I discover2.py
```

## 脚本用法与场景

所有脚本都用 `python -I` 运行（隔离模式，避免当前目录下的同名 `.py` 遮蔽标准库），
密钥只从 `HWC_AK` / `HWC_SK` 读，`REGION` / `TARGET_NAME` 在脚本头部。

### create_haier_dirs.py — 创建目录

```bash
python -I create_haier_dirs.py <path>                # 精确建一个路径
python -I create_haier_dirs.py <prefix> <lo> <hi>    # 批量 <prefix><lo>..<prefix><hi>
```

- 单路径模式：如 `/deeptest/aaa/bbb/ccc`，父目录由 CreateFsDir 自动递归创建
- 批量模式：`/x/dir 1 100` → `/x/dir1` … `/x/dir100`，8 线程并发
- 返回码：`204` 新建；`409` 已存在（幂等，重复执行安全）；其它进 `FAIL` 行
- 权限固定 755，uid/gid 默认 0

**使用场景**：给新租户/新用户开工作目录；压测前批量铺目录；重跑不会产生副作用。

### delete_dirs.py — 删除目录

```bash
python -I delete_dirs.py <path>                # 删一个
python -I delete_dirs.py <prefix> <lo> <hi>    # 批量删
```

- `202` = 删除任务已受理，异步执行，几秒后真正删完
- `404` = 路径本来就不存在
- 非空目录可能被拒绝；有父子关系时先删子目录，再删父目录

**使用场景**：清理测试目录、回收租户空间。

### probe_dirs.py — 探测目录是否存在

```bash
python -I probe_dirs.py <prefix> <lo> <hi>
python -I probe_dirs.py <single-path>
```

SFS Turbo 没有“列目录”接口，只能按名字逐个调 ShowFsDir。该接口限流 25 次/分钟，
脚本自动按 2.6 秒间隔节流（100 个约 5 分钟），输出 `exists` / `missing` / `ERR` 三组。

**使用场景**：确认某个路径是否存在、批量建完后抽查。批量创建本身已经用 204/409
说明了结果，通常不需要再整批探测一遍。

### discover2.py — 盘点区域内的所有盘

```bash
python -I discover2.py        # 换区改脚本头部的 REGIONS 列表
```

先列 IAM projects，再对每个区域调 `shares/detail`，输出每个盘的
id / name / status / az / size / type / export_location / vpc_id。

**使用场景**：接手新环境先摸底；查到盘名后填进其他脚本的 `TARGET_NAME`；
确认盘在哪个区域。

### show_share.py — 单块盘详情

```bash
python -I show_share.py                # 默认 sfs-turbo-sandbox-test
python -I show_share.py <share-name>   # 指定盘名
```

输出 JSON：id / name / status / size / share_type / az_name /
vpc_id / subnet_id / security_group_id / export_location。盘名不存在时会列出区域内的盘。

**使用场景**：挂载排障时拿 `vpc_id` 和 `list_ecs.py` 对照；确认规格容量；
`export_location` 就是挂载地址。

### list_ecs.py — 列 ECS 及所在 VPC

```bash
python -I list_ecs.py         # 换区改脚本头部的 REGION
```

列出区域内所有 ECS 的 name / status / vpc / 内网 IP / EIP，并标记疑似与 SFS
同 VPC 的机器。注意 `SFS_VPC` 常量是按 ECS `addresses` 的键名比较，若返回的键是
VPC 名称而不是 ID，标记不会出现，此时以 `vpc=` 列为准。

**使用场景**：SFS Turbo 只能同 VPC 挂载，挂不上时先确认 ECS 和盘是否在同一 VPC；
跨 VPC 需要迁移或对等连接（网段重叠时对等连接也不可行）。

### e2e_fsdir.py — 单目录端到端自测

```bash
python -I e2e_fsdir.py
```

写死了另一块盘（cn-southwest-2 / `sfs-turbo-sandbox`）和固定路径
`/apitest_api_20261123`，流程是建嵌套目录 → 重复建验证 409 → 删掉。
**建完就删，不适合当日常建目录工具用。**

**使用场景**：验证某个区域/某块盘的 API 是否通、AK 权限是否够。

### 共同约定

- 换盘/换区：改脚本头部 `REGION`、`TARGET_NAME`（`show_share.py` 可带参数临时换）
- 密钥只从环境变量读，不落盘
- 目录操作返回码：创建 `204`/`409`，删除 `202`/`404`，探测 `200`/`404`

## 踩坑速查

- **环境变量必须 `export`**：`HWC_AK=xxx` 单独一行只是 shell 变量，python 读不到，
  报 `KeyError: 'HWC_AK'`；用 `export HWC_AK=xxx` 或写成 `HWC_AK=xxx HWC_SK=yyy python ...`
- **列表 API 是 `GET /v1/{pid}/sfs-turbo/shares/detail`**：不带 `/detail` 会 404
- **嵌套路径一步建**：CreateFsDir 对 `/a/b/c` 会自动递归建父目录；重复建返回
  `409 SFS.TURBO.0114 path already exist`
- **删除是异步**：DeleteFsDir 返回 202（任务受理），不是立即删完
- **ShowFsDir 限流 25 次/分钟**（429）：批量探测必须节流；CreateFsDir 配额宽松得多
- **mode 传数字**（如 755），uid/gid 默认 0；STANDARD 型盘的 ShowFsDir 响应不含
  mode/uid/gid（仅 20MB/s/TiB 及以上规格返回）
- **手写 SDK-HMAC-SHA256 签名会被 IAM 401**（canonical 尾斜杠行为与服务端回显
  不一致），务必用官方 `huaweicloudsdkcore` 的 `Signer`；`SdkRequest` 的
  `query_params`/`header_params` 必须显式传（`None` 会炸），带 body 时签名与
  发送要用同一份 bytes
- **挂载网络**：SFS Turbo 只能 VPC 内挂载，`export_location` 的内网 IP/域名跨
  VPC 不可达（同网段≠同 VPC）；安全组放通救不了二层隔离；VPC 网段重叠时
  "添加 VPC"和对等连接都不可行
