# 前端构建阶段：产物复制进 Python 包，由 FastAPI 静态托管。
FROM docker.m.daocloud.io/library/node:22-alpine AS web
WORKDIR /build
COPY web/package.json ./
RUN npm install --no-audit --no-fund
COPY web/ ./
RUN npm run build

# 运行阶段
FROM docker.m.daocloud.io/library/python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 MUSIC_BRIDGE_HOME=/state
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml ./
COPY music_bridge ./music_bridge
# 前端产物必须先进包目录，再安装，否则 setuptools 不会把空目录打进 wheel。
COPY --from=web /build/dist ./music_bridge/static
RUN pip install --no-cache-dir .
ENTRYPOINT ["music-bridge-web"]
CMD []
