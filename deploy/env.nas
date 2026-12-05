# 飞牛 NAS 上的部署配置快照
#
# 与现场 /vol1/1000/repos/music-web/.env 一致（2026-12-05）。
# 该文件不含凭据，可以入库；现场同名 .env 由它生成。

# 曲库目录，容器内挂载为 /library。
# 既有曲库在 /vol1/1000/music，索引与歌单都已存在，容器直接复用。
MUSIC_DIR=/vol1/1000/music

# 配置与任务状态目录，容器内挂载为 /state。必须可写且持久化。
STATE_DIR=/vol1/1000/music-bridge-state

# 宿主机端口（容器内固定 8080）。
WEB_PORT=8080

# 挂在门户子路径下。nginx 的 location /music/ 不剥前缀，前端用相对路径。
BASE_PATH=/music

# 运行用户，避免生成 root 所有的曲库文件。
# 飞牛上 fuguifeng 的 UID=1000，主组 Users 的 GID=1001。
PUID=1000
PGID=1001

# 批处理模式导入目录，仅 docker compose --profile batch 需要。
IMPORT_DIR=/vol1/1000/music-bridge-imports

# 直接用 QQ 歌单 ID 时才需要；Web 页面走 GD 接口，不需要。
QQMUSIC_API_KEY=
