"""查看单块 SFS Turbo 盘的详情（VPC/子网/安全组/挂载点），只读。

用法:
  python -I show_share.py
      查默认盘 sfs-turbo-sandbox-test
  python -I show_share.py <share-name>
      指定盘名

必改（每次测试前确认）:
  REGION 默认 cn-north-4，换区改这里；盘名默认 sfs-turbo-sandbox-test，
  换盘用命令行参数指定即可，不必改常量。

环境与前置:
  - Python 3.8+，依赖 huaweicloudsdkcore（见 requirements.txt）
      首次使用: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
  - 环境变量（只从环境变量读，不落盘）:
      export HWC_AK=<AccessKey>
      export HWC_SK=<SecretKey>
  - IAM 权限: SFS Turbo FullAccess 或 ReadOnlyAccess

输出: JSON，含 id/name/status/size/share_type/az_name/vpc_id/subnet_id/
      security_group_id/export_location
"""
import json
import os
import sys
import urllib.request

from huaweicloudsdkcore.auth.credentials import BasicCredentials
from huaweicloudsdkcore.sdk_request import SdkRequest
from huaweicloudsdkcore.signer.signer import Signer

REGION = "cn-north-4"
TARGET_NAME = sys.argv[1] if len(sys.argv) > 1 else "sfs-turbo-sandbox-test"
HOST = f"sfs-turbo.{REGION}.myhuaweicloud.com"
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
    SdkRequest("GET", "https", HOST, f"/v1/{pid}/sfs-turbo/shares/detail",
               query_params=[], header_params={"X-Project-Id": pid}))
with urllib.request.urlopen(urllib.request.Request(
        f"https://{signed.host}{signed.uri}",
        headers=dict(signed.header_params)), timeout=20) as resp:
    shares = json.loads(resp.read()).get("shares", [])

for s in shares:
    if s.get("name") == TARGET_NAME:
        print(json.dumps({k: s.get(k) for k in (
            "id", "name", "status", "size", "share_type", "az_name",
            "vpc_id", "subnet_id", "security_group_id", "export_location")},
            ensure_ascii=False, indent=2))
        break
else:
    print(f"share '{TARGET_NAME}' not found in {REGION}; existing: "
          + ", ".join(s.get("name", "?") for s in shares))
    sys.exit(1)
