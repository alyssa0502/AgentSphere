import json, os, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
info=json.load(open("pkg_sandbox_1225.json",encoding="utf-8"))
os.environ["E2B_API_URL"]="https://agentsandbox.cn-north-4.myhuaweicloud.com"; os.environ["E2B_SANDBOX_URL"]=info["gw"]
from e2b import Sandbox
sb=Sandbox.connect(info["sandbox_id"],timeout=3600)
for cmd in [
 "timeout 10 pip list 2>/dev/null | head -30",
 "timeout 8 curl -s -o /dev/null -w 'ustc %{http_code} %{time_total}s\\n' https://mirrors.ustc.edu.cn/pypi/simple/fastapi/",
 "timeout 8 curl -s -o /dev/null -w 'tuna %{http_code} %{time_total}s\\n' https://pypi.tuna.tsinghua.edu.cn/simple/fastapi/",
 "timeout 8 curl -s -o /dev/null -w 'aliyun %{http_code} %{time_total}s\\n' https://mirrors.aliyun.com/pypi/simple/fastapi/",
 "timeout 8 curl -s -o /dev/null -w 'pypi %{http_code} %{time_total}s\\n' https://pypi.org/simple/fastapi/",
]:
    try:
        r=sb.commands.run(cmd,user="root",cwd="/root",timeout=20)
        print(cmd[:40],"->",r.stdout.strip() or r.stderr.strip()[:100])
    except Exception as e: print(cmd[:40],"ERR",type(e).__name__,str(e)[:120])
