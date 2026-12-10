#!/bin/bash
# aio 生命周期压测一轮（通用）：QPS × 总台数，热快照（env-aio.sh 的 TEMPLATE_ID），每台挂自己的 Turbo 子路径 /beike_anzhu/test{idx} → /home/gerr
# 业务就绪 = aio-ready.txt 七项全过（最后一个应用就绪）；--pyserver-probe --app-probe：CSV 记 python-server 与每个业务进程的就绪时刻
# 报错全部写 *.errors.csv（含 request_id/body/headers）
# 用法：bash /root/agentsphere/run_aio_phase.sh [qps=100] [总台数=4000] [pause/kill 批量间隔 s=5] [相间隔 s=5]
set -u
QPS="${1:-100}"; TOTAL="${2:-4000}"; BIV="${3:-5}"; GAP="${4:-5}"
cd /root/agentsphere/lifecycle-ops || exit 1
# shellcheck disable=SC1091
source /root/agentsphere/env-aio.sh
export E2B_SANDBOX_URL="https://${E2B_SANDBOX_URL#https://}"
mkdir -p logs
L="logs/aio_q${QPS}_${TOTAL}_iv${BIV}_$(date +%m%d_%H%M%S).log"
nohup setsid /opt/e2b-env/bin/python lifecycle_ops_bench.py --mode phase --images @images_aio.txt \
  --mount-point /home/gerr \
  --sfs-id df16bc19-eac9-11f1-8860-fa1651487b2d --sfs-root / --sfs-path '/beike_anzhu/test{idx}' \
  --pyserver-probe --app-probe \
  --qps-list "$QPS" --total "$TOTAL" --batch-size 100 --batch-interval "$BIV" --phase-gap "$GAP" --sla 3 --excel-final-only \
  > "$L" 2>&1 < /dev/null &
echo "started pid=$! log=/root/agentsphere/lifecycle-ops/$L TEMPLATE_ID=$TEMPLATE_ID qps=$QPS total=$TOTAL batch_interval=$BIV phase_gap=$GAP"
