"""列出区域内的 ECS 及所在 VPC，用于排查 SFS Turbo 挂载网络问题，只读。

用法:
  python -I list_ecs.py

必改（每次测试前确认）:
  REGION 默认 cn-north-4，换区改这里；SFS_VPC 填 SFS 盘所在 VPC，
  用于标记同 VPC 的机器，换盘后要同步改。

环境与前置:
  - Python 3.8+，依赖 huaweicloudsdkcore（见 requirements.txt）
      首次使用: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
  - 环境变量（只从环境变量读，不落盘）:
      export HWC_AK=<AccessKey>
      export HWC_SK=<SecretKey>
  - IAM 权限: ECS 读权限（如 ECS ReadOnlyAccess）

注意: SFS_VPC 是按 ECS addresses 的键名比较，若返回的是 VPC 名称而非 ID，
      标记可能不出现，此时以输出中的 vpc= 列为准
"""
import json
import os
import urllib.request

from huaweicloudsdkcore.auth.credentials import BasicCredentials
from huaweicloudsdkcore.sdk_request import SdkRequest
from huaweicloudsdkcore.signer.signer import Signer

REGION = "cn-north-4"
SFS_VPC = "f3378f57-83d8-4234-b22d-4ade0019ac9e"   # vpc-sandbox-test
AK, SK = os.environ["HWC_AK"], os.environ["HWC_SK"]

signed = Signer(BasicCredentials(AK, SK)).sign(
    SdkRequest("GET", "https", "iam.myhuaweicloud.com", "/v3/auth/projects",
               query_params=[], header_params={}))
with urllib.request.urlopen(urllib.request.Request(
        f"https://{signed.host}{signed.uri}",
        headers=dict(signed.header_params)), timeout=20) as resp:
    projects = json.loads(resp.read())
pid = next(p["id"] for p in projects["projects"] if p["name"] == REGION)

signed = Signer(BasicCredentials(AK, SK, pid)).sign(
    SdkRequest("GET", "https", f"ecs.{REGION}.myhuaweicloud.com",
               f"/v1/{pid}/cloudservers/detail", query_params=[("limit", "200")],
               header_params={"X-Project-Id": pid}))
with urllib.request.urlopen(urllib.request.Request(
        f"https://{signed.host}{signed.uri}",
        headers=dict(signed.header_params)), timeout=20) as resp:
    servers = json.loads(resp.read()).get("servers", [])

print(f"ECS total: {len(servers)}")
for s in servers:
    for vpc_name, addrs in (s.get("addresses") or {}).items():
        fixed = [a["addr"] for a in addrs if a.get("OS-EXT-IPS:type") == "fixed"]
        fips = [a["addr"] for a in addrs if a.get("OS-EXT-IPS:type") == "floating"]
        in_vpc = " <== IN vpc-sandbox-test" if vpc_name == SFS_VPC else ""
        print(f"  {s.get('name')}  status={s.get('status')}  vpc={vpc_name}  "
              f"fixed={fixed}  eip={fips}{in_vpc}")
