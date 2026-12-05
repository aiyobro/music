#!/usr/bin/env bash
#
# 把仓库代码同步到飞牛 NAS 的部署目录
#
# 用法：
#   ./deploy/sync-nas.sh              # 本机执行，经 ssh fnOS
#   在 NAS 上执行时用 NAS_DIR 指向本机路径
#
# 只同步代码，不碰现场 .env（由 deploy/install-nas.sh 从 env.nas 生成），
# 不碰现场的运行时状态目录。

set -euo pipefail

NAS_HOST="${NAS_HOST:-fnOS}"
NAS_DIR="${NAS_DIR:-/vol1/1000/repos/music-web}"
REPO_DIR="${REPO_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"

log() { echo "[$(date '+%F %T')] $*"; }

# 源目录与目标目录相同就没有同步的必要，直接跳过，避免 tar 自我覆盖。
if [[ "${REPO_DIR}" == "${NAS_DIR}" ]]; then
    log "源目录与目标目录相同（${NAS_DIR}），跳过同步"
    exit 0
fi

log "同步 ${REPO_DIR} → ${NAS_HOST}:${NAS_DIR}"
tar -C "${REPO_DIR}" \
    --exclude=.git --exclude=.claude --exclude=.env \
    --exclude=node_modules --exclude=dist --exclude=__pycache__ \
    --exclude='*.egg-info' --exclude=.music-bridge \
    -cf - . | ssh "${NAS_HOST}" "mkdir -p '${NAS_DIR}' && tar -C '${NAS_DIR}' -xf -"

log "同步完成"
