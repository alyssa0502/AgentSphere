#!/bin/bash
# anzhu 生命周期压测一轮（通用）：QPS × 总台数，热快照（env-anzhu.sh 的 TEMPLATE_ID），每台挂自己的 Turbo 子路径 /beike_anzhu/test{idx} → /data/person-agent
# Turbo = sfs-turbo-1000m（HPC 1000M，ID ecb0788d-eebf-11f1-b602-fa16520f410a，直接传脚本）；业务就绪 = /readyz 首次 200（Codex 应用就绪）
# 报错全部写 *.errors.csv（含 request_id/body/headers）
# 用法：bash /root/agentsphere/run_anzhu_phase.sh [qps=100] [总台数=4000] [pause/kill 批量间隔 s=10] [相间隔 s=10]
set -u
QPS="${1:-100}"; TOTAL="${2:-4000}"; BIV="${3:-10}"; GAP="${4:-10}"
cd /root/agentsphere/lifecycle-ops || exit 1
# shellcheck disable=SC1091
source /root/agentsphere/env-anzhu.sh
export E2B_SANDBOX_URL="https://${E2B_SANDBOX_URL#https://}"
mkdir -p logs
L="logs/anzhu_q${QPS}_${TOTAL}_hpc_iv${BIV}_$(date +%m%d_%H%M%S).log"
nohup setsid /opt/e2b-env/bin/python lifecycle_ops_bench.py --mode phase \
  --mount-point /data/person-agent \
  --sfs-id ecb0788d-eebf-11f1-b602-fa16520f410a --sfs-root / --sfs-path '/beike_anzhu/test{idx}' \
  --health-url http://127.0.0.1:8080/readyz \
  --qps-list "$QPS" --total "$TOTAL" --batch-size 100 --batch-interval "$BIV" --phase-gap "$GAP" --sla 3 --excel-final-only \
  > "$L" 2>&1 < /dev/null &
echo "started pid=$! log=/root/agentsphere/lifecycle-ops/$L TEMPLATE_ID=$TEMPLATE_ID qps=$QPS total=$TOTAL batch_interval=$BIV phase_gap=$GAP"
