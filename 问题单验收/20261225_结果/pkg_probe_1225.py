# -*- coding: utf-8 -*-
import json, os, sys, time, urllib.request, urllib.error
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE="https://agentsandbox.cn-north-4.myhuaweicloud.com"; KEY=os.environ["E2B_API_KEY"]
GW="https://agent-gateway-x3x9-mrsdizlege.agentgateway.cn-north-4.huaweicloud-agentnetwork.com"
REF="eefda6e5-e222-479b-b6db-24a73fca0878:ddf2eaa8-76f5-46f9-8457-59e8f7654984"; SFS="23276952-f76e-11f1-b602-fa16520f410a"
OUT="pkg_sandbox_1225.json"
def req(m,p,b=None,t=60):
    d=json.dumps(b).encode() if b is not None else None
    r=urllib.request.Request(BASE+p,data=d,method=m,headers={"X-API-KEY":KEY,"Content-Type":"application/json"})
    try:
        with urllib.request.urlopen(r,timeout=t) as resp:
            raw=resp.read().decode(); return resp.status,(json.loads(raw) if raw.strip() else None)
    except urllib.error.HTTPError as e: return e.code,e.read().decode("utf-8","replace")[:400]
st,b=req("POST","/sandboxes",{"templateID":REF,"timeout":3600,"metadata":{"bench":"pkg-startup"},
    "storageConfig":{"sfsTurboMounts":[{"sfsTurboId":SFS,"sharePath":"/test/test1","mountDir":"/data/person-agent"}]}})
print("create",st,str(b)[:160])
sid=b["sandboxID"]
os.environ["E2B_API_URL"]=BASE; os.environ["E2B_SANDBOX_URL"]=GW
from e2b import Sandbox
sb=Sandbox.connect(sid,timeout=3600)
r=sb.commands.run(r"""
echo "== py =="; which python3 python3.12 pip3 pip; python3 --version 2>&1; python3.12 --version 2>&1; python3 -m pip --version 2>&1 | head -1
echo "== venv =="; python3 -c 'import venv,ensurepip; print("venv ok")' 2>&1
echo "== tools =="; which curl tar gzip fio; 
echo "== disk =="; df -hT / /tmp /data/person-agent | tail -4; mount | grep person-agent
echo "== mem =="; free -m | head -2
echo "== pip conf =="; cat /etc/pip.conf ~/.pip/pip.conf ~/.config/pip/pip.conf 2>/dev/null | head -10
echo "== pip index test =="; timeout 10 curl -s -o /dev/null -w 'pypi.huawei=%{http_code}\n' https://mirrors.huaweicloud.com/repository/pypi/simple/ 2>&1
""",user="root",cwd="/root",timeout=60)
print(r.stdout)
json.dump({"sandbox_id":sid,"ref":REF,"sfs":SFS,"gw":GW},open(OUT,"w",encoding="utf-8"),indent=2)
