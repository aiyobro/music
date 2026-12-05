# 部署配置

这个目录是**现场配置的源头**。改配置改这里，再同步到 NAS，不要只改现场文件，
否则仓库与现场会漂移，每次都要上机器查。

| 文件 | 用途 |
|---|---|
| `env.nas` | 飞牛 NAS 上的 `.env` 模板（曲库路径、端口、子路径、UID/GID） |
| `install-nas.sh` | 同步代码 → 生成现场 `.env` → 构建镜像 → 启动容器 |
| `frpc-music.nas` | NAS 侧 frpc 代理规则片段（对应现场 `/etc/frp/frpc.toml`） |
| `nginx-music.vps` | VPS 侧 nginx location 片段（对应现场 `/etc/nginx/conf.d/aiyobro.conf`） |

## 现场部署位置

- 代码：`/vol1/1000/repos/music-web`
- 曲库：`/vol1/1000/music`（容器内 `/library`）
- 状态：`/vol1/1000/music-bridge-state`（容器内 `/state`）
- 容器：`music-bridge-web`，`restart: unless-stopped`

## 公网链路

```
浏览器 https://www.aiyobro.cn/music/
  → VPS nginx 443（证书 aiyobro.cn）
  → auth_request /portal/verify 校验门户 cookie
  → upstream music_backend (127.0.0.1:34311)
  → frp 隧道
  → NAS 127.0.0.1:8080 → 容器 music-bridge-web
```

三个关键约定：

1. **不剥前缀**。nginx 不 rewrite 掉 `/music`，music-bridge 用 `BASE_PATH=/music`
   自己处理前缀，前端资源是相对路径。在 nginx 侧去前缀会让静态资源 404。
2. **路径区分服务**。证书 SAN 只有 `aiyobro.cn` 和 `www.aiyobro.cn` 两个名字，
   不能用子域名区分，所有服务共用 443 靠路径分。
3. **映射口只在本机**。frps 的 `proxyBindAddr = "127.0.0.1"`，映射口（34301-34399）
   不对公网开放。

## 重新部署

```bash
# 从本机（需能 SSH 到 NAS）
tar -C . --exclude=.git --exclude=.claude --exclude=node_modules \
    --exclude=dist --exclude=__pycache__ -cf - . \
  | ssh fnOS 'mkdir -p /vol1/1000/repos/music-web && tar -C /vol1/1000/repos/music-web -xf -'

ssh fnOS 'cd /vol1/1000/repos/music-web && ./deploy/install-nas.sh'
```

或直接在 NAS 上跑 `deploy/install-nas.sh`（脚本会自己同步仓库内容到部署目录）。

## 排查

```bash
ssh fnOS 'cd /vol1/1000/repos/music-web && docker compose logs -f music-bridge-web'
ssh fnOS 'docker logs music-bridge-web --tail 50'
ssh fnOS 'docker ps --filter name=music-bridge-web'          # 健康状态
ssh vps  'ss -tln | grep 34311'                              # frp 映射口
ssh vps  'tail -50 /var/log/nginx/error.log | grep music'    # nginx 错误
```

GD 音乐台上游 503 较频繁，搜索偶发失败属上游抖动，代码已带 3 次重试。
