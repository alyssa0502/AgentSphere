#!/bin/bash
# anzhu 生命周期压测一轮：QPS 100 × 4000 台，热快照（env-anzhu.sh 的 TEMPLATE_ID），每台挂自己的 Turbo 子路径 /beike_anzhu/test{idx} → /data/person-agent
# 业务就绪 = /readyz 首次 200；pause/kill 一次 100、间隔 5s；报错全部写 *.errors.csv（含 request_id/body/headers）
# 用法：bash /root/agentsphere/run_q100_4000.sh [qps列表，默认 100] [总台数，默认 4000]
set -u
QPS="${1:-100}"; TOTAL="${2:-4000}"
cd /root/agentsphere/lifecycle-ops || exit 1
# shellcheck disable=SC1091
source /root/agentsphere/env-anzhu.sh
export E2B_SANDBOX_URL="https://${E2B_SANDBOX_URL#https://}"
mkdir -p logs
L="logs/anzhu_q${QPS}_${TOTAL}_$(date +%m%d_%H%M%S).log"
nohup setsid /opt/e2b-env/bin/python lifecycle_ops_bench.py --mode phase \
  --mount-point /data/person-agent \
  --sfs-id df16bc19-eac9-11f1-8860-fa1651487b2d --sfs-root / --sfs-path '/beike_anzhu/test{idx}' \
  --health-url http://127.0.0.1:8080/readyz \
  --qps-list "$QPS" --total "$TOTAL" --batch-size 100 --batch-interval 5 --sla 3 \
  > "$L" 2>&1 < /dev/null &
echo "started pid=$! log=/root/agentsphere/lifecycle-ops/$L TEMPLATE_ID=$TEMPLATE_ID"
