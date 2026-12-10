#!/bin/bash
# aio 生命周期压测（测试模型：create→pause→connect→kill 四相串行；pause/kill 一次 100 台、间隔 10s；相间隔 10s）
# 镜像 = env-aio-sfs.sh 的新模板（/etc/hosts 写了 Turbo 域名）；Turbo ecb0788d（sfs-turbo-1000m），每台挂 /beike_anzhu/test{idx} → /data/person-agent
# 业务就绪 = aio-ready 七项全过；--pyserver-probe --app-probe 记 python-server 与各业务进程就绪时刻；报错写 *.errors.csv（含平台返回原文）
# 用法：bash /root/agentsphere/run_aio_sfs_phase.sh [qps列表=10,50] [总台数=4000] [pause/kill 批量间隔 s=10] [相间隔 s=10] [挂载点=/data/person-agent]
set -u
QPSL="${1:-10,50}"; TOTAL="${2:-4000}"; BIV="${3:-10}"; GAP="${4:-10}"; MP="${5:-/data/person-agent}"
cd /root/agentsphere/lifecycle-ops || exit 1
# shellcheck disable=SC1091
source /root/agentsphere/env-aio-sfs.sh
export E2B_SANDBOX_URL="https://${E2B_SANDBOX_URL#https://}"
mkdir -p logs
L="logs/aio_sfs_q${QPSL//,/_}_${TOTAL}_iv${BIV}_$(date +%m%d_%H%M%S).log"
nohup setsid /opt/e2b-env/bin/python lifecycle_ops_bench.py --mode phase --images @images_aio_sfs.txt \
  --mount-point "$MP" \
  --sfs-id ecb0788d-eebf-11f1-b602-fa16520f410a --sfs-root / --sfs-path '/beike_anzhu/test{idx}' \
  --pyserver-probe --app-probe \
  --qps-list "$QPSL" --total "$TOTAL" --batch-size 100 --batch-interval "$BIV" --phase-gap "$GAP" --sla 3 --excel-final-only \
  > "$L" 2>&1 < /dev/null &
echo "started pid=$! log=/root/agentsphere/lifecycle-ops/$L TEMPLATE_ID=$TEMPLATE_ID qps_list=$QPSL total=$TOTAL batch_interval=$BIV phase_gap=$GAP mount=$MP"
