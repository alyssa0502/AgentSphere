#!/bin/bash
# anzhu 只测 create → kill（--phases create,kill），可连续多轮（轮间无间隔）：QPS × 总台数 × 轮数，热快照（env-anzhu.sh），
# 每台挂自己的 Turbo 子路径 /beike_anzhu/test{idx} → /data/person-agent（sfs-turbo-1000m，ecb0788d-eebf-11f1-b602-fa16520f410a 直接传脚本）
# create 链 = create→echo ok→挂载探测；kill 一次 100 台、间隔 10s；报错写 *.errors.csv
# 用法：bash /root/agentsphere/run_anzhu_create_kill.sh [qps=200] [总台数=4000] [kill 批量间隔 s=10] [相间隔 s=10] [轮数=1]
set -u
QPS="${1:-200}"; TOTAL="${2:-4000}"; BIV="${3:-10}"; GAP="${4:-10}"; ROUNDS="${5:-1}"
cd /root/agentsphere/lifecycle-ops || exit 1
# shellcheck disable=SC1091
source /root/agentsphere/env-anzhu.sh
export E2B_SANDBOX_URL="https://${E2B_SANDBOX_URL#https://}"
mkdir -p logs
IM=images_ck_${ROUNDS}.txt
{ echo "# create→kill 连续 ${ROUNDS} 轮：同一镜像重复 = 多轮（R1..R${ROUNDS}），轮间无间隔"; for i in $(seq 1 "$ROUNDS"); do printf '%s  name=anzhu-R%s\n' "$TEMPLATE_ID" "$i"; done; } > "$IM"
L="logs/anzhu_ck_q${QPS}_${TOTAL}_hpc_iv${BIV}_x${ROUNDS}_$(date +%m%d_%H%M%S).log"
nohup setsid /opt/e2b-env/bin/python lifecycle_ops_bench.py --mode phase --phases create,kill --images @"$IM" \
  --mount-point /data/person-agent \
  --sfs-id ecb0788d-eebf-11f1-b602-fa16520f410a --sfs-root / --sfs-path '/beike_anzhu/test{idx}' \
  --qps-list "$QPS" --total "$TOTAL" --batch-size 100 --batch-interval "$BIV" --phase-gap "$GAP" --sla 3 --excel-final-only \
  > "$L" 2>&1 < /dev/null &
echo "started pid=$! log=/root/agentsphere/lifecycle-ops/$L TEMPLATE_ID=$TEMPLATE_ID qps=$QPS total=$TOTAL rounds=$ROUNDS kill_batch_interval=$BIV phase_gap=$GAP"
