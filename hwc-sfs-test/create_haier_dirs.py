"""在 SFS Turbo 盘上创建目录（父目录自动递归创建，可重复执行）。

用法:
  python -I create_haier_dirs.py <path>
      精确建一个路径，如 /deeptest/aaa/bbb/ccc
  python -I create_haier_dirs.py <prefix> <lo> <hi>
      批量建 <prefix><lo>..<prefix><hi>，如 /x/dir 1 100 -> /x/dir1../x/dir100

必改（每次测试前确认）:
  下面的 REGION / TARGET_NAME 默认是 cn-north-4 / sfs-turbo-sandbox-test；
  换盘或换区必须先改这两个常量，否则会操作默认那块盘，share_id 自动查。

环境与前置:
  - Python 3.8+，依赖 huaweicloudsdkcore（见 requirements.txt）
      首次使用: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
      （Ubuntu 24.04 直接 pip install 会被 PEP 668 拦截）
  - 环境变量（只从环境变量读，不落盘）:
      export HWC_AK=<AccessKey>
      export HWC_SK=<SecretKey>
  - IAM 权限: SFS Turbo FullAccess
  - 网络: 能访问 iam.myhuaweicloud.com 与 sfs-turbo.<REGION>.myhuaweicloud.com

返回码:
  204 = 新建成功; 409 = 已存在（幂等，算成功）; 其它打印为 FAIL
  目录权限固定 755，uid/gid 默认 0
"""
import concurrent.futures
import json
import os
import sys
import urllib.request

from huaweicloudsdkcore.auth.credentials import BasicCredentials
from huaweicloudsdkcore.sdk_request import SdkRequest
from huaweicloudsdkcore.signer.signer import Signer

REGION = "cn-north-4"
TARGET_NAME = "sfs-turbo-sandbox-test"
HOST = f"sfs-turbo.{REGION}.myhuaweicloud.com"

# parse args first so a usage error never turns into KeyError on HWC_AK
if len(sys.argv) == 2:                       # single exact path
    TARGETS = [sys.argv[1]]
elif len(sys.argv) == 4:                     # <prefix><lo>..<prefix><hi>
    TARGETS = [f"{sys.argv[1]}{i}"
               for i in range(int(sys.argv[2]), int(sys.argv[3]) + 1)]
else:
    print(__doc__)
    sys.exit(2)

AK, SK = os.environ["HWC_AK"], os.environ["HWC_SK"]


def send(pid, method, path, body_dict=None, timeout=20):
    body = json.dumps(body_dict).encode() if body_dict is not None else None
    hdrs = {"X-Project-Id": pid}
    if body:
        hdrs["Content-Type"] = "application/json;charset=UTF-8"
    req = SdkRequest(method, "https", HOST, path, query_params=[],
                     header_params=hdrs, body=body)
    signed = Signer(BasicCredentials(AK, SK, pid)).sign(req)
    r = urllib.request.Request(f"https://{signed.host}{signed.uri}",
                               data=body if body else None,
                               headers=dict(signed.header_params), method=method)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


# 1) project_id for cn-north-4
iam_req = SdkRequest("GET", "https", "iam.myhuaweicloud.com", "/v3/auth/projects",
                     query_params=[], header_params={})
signed = Signer(BasicCredentials(AK, SK)).sign(iam_req)
with urllib.request.urlopen(urllib.request.Request(
        f"https://{signed.host}{signed.uri}",
        headers=dict(signed.header_params)), timeout=20) as resp:
    projects = json.loads(resp.read())
pid = next(p["id"] for p in projects["projects"] if p["name"] == REGION)
print(f"project_id = {pid}")

# 2) find the share by name
st, raw = send(pid, "GET", f"/v1/{pid}/sfs-turbo/shares/detail")
assert st == 200, f"list shares failed: {st} {raw[:200]}"
shares = json.loads(raw).get("shares", [])
hit = [s for s in shares if s.get("name") == TARGET_NAME]
assert hit, f"share '{TARGET_NAME}' not found in {REGION}; existing: " + \
    ", ".join(s.get("name", "?") for s in shares)
s = hit[0]
share_id = s["id"]
print(f"share = {s.get('name')}  id={share_id}  status={s.get('status')}  "
      f"size={s.get('size')}GB  type={s.get('share_type')}  az={s.get('az_name')}")

# 3) create each target path
created, existed, failed = 0, 0, []


def mk(path):
    st, raw = send(pid, "POST", f"/v1/{pid}/sfs-turbo/shares/{share_id}/fs/dir",
                   {"path": path, "mode": 755})
    return path, st, raw


with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
    for path, st, raw in ex.map(mk, TARGETS):
        if st == 204:
            created += 1
        elif st == 409:
            existed += 1
        else:
            failed.append((path, st, raw[:120]))
        done = created + existed + len(failed)
        if done % 500 == 0:
            print(f"  progress: {done}/{len(TARGETS)}")

print(f"done: created(204)={created}  already_exist(409)={existed}  failed={len(failed)}")
for path, st, raw in failed:
    print(f"  FAIL {path}: {st} {raw}")
