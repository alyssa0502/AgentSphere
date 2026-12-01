"""单目录端到端自测：建嵌套目录 -> 重复建验 409 -> 删除，写死一块盘。

用法:
  python -I e2e_fsdir.py
      无参数，固定操作 /apitest_api_20261123 及其子目录

必改（每次测试前确认）:
  REGION / PID / SHARE 写死为 cn-southwest-2 的 sfs-turbo-sandbox；
  换盘必须同时改这三个常量（该脚本不按盘名查 share_id）。

环境与前置:
  - Python 3.8+，依赖 huaweicloudsdkcore（见 requirements.txt）
      首次使用: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
  - 环境变量（只从环境变量读，不落盘）:
      export HWC_AK=<AccessKey>
      export HWC_SK=<SecretKey>
  - IAM 权限: SFS Turbo FullAccess（需要写权限）

注意: 会创建并删除测试目录，不适合当日常建删工具；仅用于验证 API 通路和权限
"""
import json
import os
import sys
import urllib.request

from huaweicloudsdkcore.auth.credentials import BasicCredentials
from huaweicloudsdkcore.sdk_request import SdkRequest
from huaweicloudsdkcore.signer.signer import Signer

REGION = "cn-southwest-2"
PID = "b1cada1c234f4571a89274cced4861e0"
SHARE = "fea9ad8e-d1fe-11f1-b690-fa16446e05c1"   # sfs-turbo-sandbox
HOST = f"sfs-turbo.{REGION}.myhuaweicloud.com"
AK, SK = os.environ["HWC_AK"], os.environ["HWC_SK"]


def send(method, path, body_dict=None, timeout=20):
    body = json.dumps(body_dict).encode() if body_dict is not None else None
    hdrs = {"X-Project-Id": PID}
    if body:
        hdrs["Content-Type"] = "application/json;charset=UTF-8"
    req = SdkRequest(method, "https", HOST, path, query_params=[],
                     header_params=hdrs, body=body)
    signed = Signer(BasicCredentials(AK, SK, PID)).sign(req)
    url = f"https://{signed.host}{signed.uri}"
    r = urllib.request.Request(url, data=body if body else None,
                               headers=dict(signed.header_params), method=method)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def show(tag, st, raw):
    print(f"{tag}: HTTP {st}" + (f"  {raw[:200]}" if raw.strip() else ""))
    return st, raw


base = "/apitest_api_20261123"
sub = base + "/sub"

# 1) create (accept 204 new / 409 already exist from a previous run)
st, raw = send("POST", f"/v1/{PID}/sfs-turbo/shares/{SHARE}/fs/dir",
               {"path": sub, "mode": 755})
show("1) POST nested /apitest_api_20261123/sub", st, raw)
# 204 = created now; 409 = created by earlier run. Either way it exists.
# 2) duplicate create -> expect 409
st, raw = send("POST", f"/v1/{PID}/sfs-turbo/shares/{SHARE}/fs/dir",
               {"path": sub, "mode": 755})
show("2) POST same path again (expect 409)", st, raw)

# 3) cleanup: delete sub then base
for p in (sub, base):
    st, raw = send("DELETE", f"/v1/{PID}/sfs-turbo/shares/{SHARE}/fs/dir",
                   {"path": p})
    show(f"3) DELETE {p}", st, raw)
