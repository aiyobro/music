#!/usr/bin/env bash
#
# 飞牛 NAS 上的 music-bridge Web 服务部署
#
# 用法（在 NAS 上）：
#   ./deploy/install-nas.sh
#
# 做两件事：
#   1. 用 deploy/env.nas 生成现场 .env
#   2. 构建镜像并启动容器
#
# 代码同步用 deploy/sync-nas.sh 单独执行；本脚本假定代码已经在目标目录。
# 现场 .env 与仓库 deploy/env.nas 的差异只应出现在被刻意修改过的项。
# 需要改配置时改 deploy/env.nas（入库），再重跑本脚本同步到现场，
# 不要只改现场的 .env——否则仓库与现场会漂移。

set -euo pipefail

NAS_DIR="${NAS_DIR:-/vol1/1000/repos/music-web}"
ENV_TEMPLATE="${NAS_DIR}/deploy/env.nas"

log() { echo "[$(date '+%F %T')] $*"; }

[[ -d "${NAS_DIR}" ]] || { echo "部署目录不存在：${NAS_DIR}，先跑 deploy/sync-nas.sh" >&2; exit 1; }
[[ -f "${ENV_TEMPLATE}" ]] || { echo "缺少配置模板：${ENV_TEMPLATE}" >&2; exit 1; }

log "生成现场 .env"
cp "${ENV_TEMPLATE}" "${NAS_DIR}/.env"

log "构建镜像并启动"
cd "${NAS_DIR}"
docker compose build
docker compose up -d music-bridge-web

sleep 5
log "检查健康状态"
docker ps --filter name=music-bridge-web --format '{{.Names}} | {{.Status}} | {{.Ports}}'

# 现场 .env 里若有 BASE_PATH，健康检查要带上该前缀（应用自身按前缀挂载路由）。
WEB_PORT_VALUE="$(grep '^WEB_PORT=' "${NAS_DIR}/.env" | cut -d= -f2)"
BASE_PATH_VALUE="$(grep '^BASE_PATH=' "${NAS_DIR}/.env" | cut -d= -f2)"
HEALTH_URL="http://127.0.0.1:${WEB_PORT_VALUE}${BASE_PATH_VALUE}/api/health"
log "健康检查 ${HEALTH_URL}"
curl -sf "${HEALTH_URL}"

log "完成。公网入口：https://www.aiyobro.cn/music/"
