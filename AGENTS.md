# 项目导航

先读取 `/root/.agent-rules/WORKFLOW.md`；本文件只维护项目约定。

- 日常使用：`README.md`；完整接口和授权：`docs/REFERENCE.md`；实测边界：`VALIDATION.md`。
- 部署配置与现场状态：`deploy/`（`env.nas` 是现场 `.env` 的源头，改配置改这里）。
- `music_bridge/cli.py`：命令入口、进度、正常停止；`engine.py`：迁移检查点与提交。
- `web.py`：FastAPI 层（搜索、歌单、下载、任务查询、曲库状态）；`library_status.py`：曲库状态汇总（只读扫描）；`web/`：Vue 3 前端，产物打进包内由 StaticFiles 托管。
- `storage.py`：NAS 本机/容器挂载文件存储；`nas.py`、`session.py`：电脑经飞牛 API 上传与授权回读。
- `scripts/run.ps1`：电脑手动运行；`Dockerfile`、`compose.yaml`：独立容器批任务。
- `.music-bridge/` 是忽略的真实任务与凭据目录，不提交、不输出其中凭据或整个配置。

## NAS 部署

- 部署目录 `/vol1/1000/repos/music`，代码目录，与仓库同名。
- 现场 `.env` 由 `deploy/env.nas` 生成，不入库；模板入库。
- 曲库 `/vol1/1000/music`（容器内 `/library`），状态 `/vol1/1000/music-bridge-state`（容器内 `/state`），两者都是数据目录，不放在代码目录里。
- 重新部署：`./deploy/sync-nas.sh` 同步代码，`./deploy/install-nas.sh` 生成配置、构建镜像、启动容器。
- 容器 `music-bridge-web`，`restart: unless-stopped`，以 `PUID=1000`/`PGID=1001`（`fuguifeng:Users`）运行，避免生成 root 所有的曲库文件。

## 公网接入

- 入口 `https://www.aiyobro.cn/music/`，经 VPS nginx `location /music/` 反代到 frp 映射口 34311，映射口只监听 127.0.0.1。
- nginx 侧带门户 `auth_request` 校验，**不要用 rewrite 去掉前缀**：服务用 `BASE_PATH=/music` 自己处理前缀，前端资源是相对路径，去前缀会导致静态资源 404。
- 证书 SAN 只有 `aiyobro.cn` 和 `www.aiyobro.cn`，所有服务共用 443 靠路径区分，不能用子域名。

## 验证

`python -m unittest discover -s tests -q`、`git diff --check`、`docker compose config --quiet`。测试不访问真实音乐接口。镜像构建、NAS 部署和 Linux 实机验证必须单独记录，不能从离线测试推断已成功。GD 上游 503 频繁，搜索偶发失败属上游抖动，代码已带重试，不要因此降低限速。

批量迁移默认交给独立程序执行，提供启动命令、日志和单次状态查询。不要为了等待下载完成持续调用模型轮询；只有用户明确要求代为守候时才持续跟踪。不自动创建定时重试、无限重试失败歌曲或降低 GD 限速。

切换电脑/API 与 NAS 本地模式前确认旧写入任务已退出；同一曲库串行写入，保持逻辑 nas_root 一致，换机器导入清单并依赖共享索引去重，不复制登录态。崩溃写锁须核对 owner 和存活进程，不自动过期抢占。
