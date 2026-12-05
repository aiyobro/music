# 验证记录

## 2026-12-05：0.2.0 Web 页面

### 新增能力

- 新增 `music_bridge/web.py`：FastAPI 层，暴露搜索、网易云歌单读取、用户歌单列表、单曲与整单下载、任务进度查询。
- 新增 `web/`：Vue 3 + Vite 前端，三个页签（搜索歌曲 / 歌单 / 任务）。前端产物打进 Python 包，由 StaticFiles 托管，支持 `MUSIC_BRIDGE_BASE_PATH` 子路径挂载。
- Dockerfile 改为多阶段构建（node 构建前端 + python 运行），compose 新增 `music-bridge-web` 服务；原批处理服务保留在 `batch` profile 下，避免默认启动。

### 自动化验证

- `python -m unittest discover -s tests -q` 共 **63 项通过**（原 47 项 + 新增 16 项 Web 测试）。
- Web 测试用 `TestClient` 与模拟 GD 覆盖：健康检查、搜索结果归一化、空关键词拒绝、歌单解析与分享链接取 ID、非法歌单 ID 拒绝、用户歌单列表、非法用户 ID 拒绝、下载单曲固化候选、下载整单逐首固化候选、任务列表与明细、未知任务 404、曲目信息不完整拒绝、普通 dict 入参兼容（回归：服务层曾按模型属性访问，真实搜索路径会崩）。
- 模拟探测下验证下载真的落盘：单曲与整单各 3 首，文件出现在曲库目录、本地临时音频被清理、索引写入。

### 真实环境验证

- GD 音乐台接口实测（无官方文档，从站点前端 JS 逆向 + 逐类型探测确认）：`search`、`search_album`、`search_playlist`、`url`、`lyric`、`pic`、`playlist`、`userlist` 均返回 200。`playlist` 实际是网易云原生结构，`source` 参数被忽略（传 `joox` 仍返回网易云歌单），曲目 `id` 可直接喂给 `url` 下载。`userlist` 实测传用户 ID 返回 851 个歌单。
- `source` 取值受限：`tencent`、`kuwo`、`migu` 均返回 400，只有 `netease`、`joox`、`bilibili` 可用；上游 503 频繁，现有 7 秒 1 次限速必须保留。
- 真实下载链路：搜索 → 歌单 → 下载 → ffprobe 探测 → 写标签 → SHA-256 → 落盘 `曲库/歌手/专辑/` → 生成 M3U8 → 清理本地临时文件，全链路通过。实测 FLAC 66,041,443 字节，24bit/48kHz。
- 整单批量：3 首全部 `saved`，索引快照与 M3U8 正常。重复下载同一首返回 `existing`，未重复下载，确认去重生效。
- 容器验证：镜像构建成功，`music_bridge-web` 入口启动正常，`/api/health` 返回版本 0.2.0，首页与静态资源 200；容器内发起真实下载，FLAC 落在宿主挂载目录，状态目录与曲库目录分离正确，本地临时文件已清理。
- 可复现构建：`docker build --no-cache` 从干净状态重建，产物镜像 232MB；包内 `music_bridge/static/` 含 `index.html` 与 `assets/`，`music_bridge.__version__` 为 0.2.0。用该镜像重新起容器，复测搜索、歌单、用户歌单列表、真实单曲下载（FLAC 落宿主挂载目录）与子路径挂载均通过。
- 子路径挂载：`MUSIC_BRIDGE_BASE_PATH=/music` 下 `/music/` 首页、`/music/api/health`、`/music/assets/*` 均 200，前端资源用相对路径，nginx 侧不需 rewrite。

### 飞牛 NAS 真机部署（2026-12-05）

- 部署位置 `/vol1/1000/repos/music`，镜像 `music-bridge:local`（NAS 上 `docker compose build` 构建成功），容器 `music-bridge-web` 以 `PUID=1000`/`PGID=1001`（`fuguifeng:Users`）运行，`restart: unless-stopped`，健康检查通过。
- 卷挂载：曲库 `/vol1/1000/music` → `/library`，状态目录 `/vol1/1000/music-bridge-state` → `/state`。
- **复用既有曲库索引**：容器读取 `/vol1/1000/music/.music-bridge/index-history` 的既有快照，下载已存在的《我不难过》返回 `existing` 未重复下载；新曲目《屋顶》《布拉格广场》返回 `saved` 并真实落盘，FLAC/歌词/封面属主为 `fuguifeng:Users`，无 root 属主文件。索引快照序号递增到 310。
- 公网接入：`BASE_PATH=/music`，经 frp 映射到 VPS `34311`，nginx `location /music/` 走门户 `auth_request` 校验后反代（不剥前缀，前端相对路径资源正常加载）。带门户会话 cookie 实测：`/music/`、`/music/api/health`、`/music/assets/*` 均 200，未登录返回 302 跳 `/portal/login?redirect=/music/`。
- **公网端到端下载实测通过**：从公网发起《布拉格广场》下载 → `saved` → FLAC（34.9MB）落在 NAS 曲库 `曲库/蔡依林、周杰伦/布拉格广场/`。
- 容器重启后自动恢复为 healthy，任务记录仍在（状态持久化在挂载的状态目录）。
- 目录归位：11 月的旧副本 `/vol1/1000/repos/music` 的 `.git/HEAD` 缺失（Codex 工具残留），本次部署先落在 `music-web`，后连同旧副本一并清理并把部署目录改回 `repos/music`，与仓库名一致。旧副本里的两个 QQ 歌单迁移任务状态均为 `saved`/`existing`，歌曲早已落盘在曲库，曲库索引在 `/vol1/1000/music/.music-bridge/` 不受影响。

### 已知问题与修复

- compose 的 `IMPORT_DIR` 原为必填变量，但 compose 会校验全部服务（含 `batch` profile），导致**只部署 Web 服务时因未配置 IMPORT_DIR 而无法启动**。已改为有默认值 `${IMPORT_DIR:-/vol1/1000/music-bridge-imports}`。

### 尚未验证

- 浏览器端未做人工交互验证（当前环境无可用浏览器），页面交互仅通过接口层测试覆盖；公网实测中浏览器已能打开页面并轮询任务列表，但未逐个点测下载按钮。
- GD 上游 503 时的页面错误提示与重试策略未做长时间压力验证；公网实测时观察到一次搜索瞬时失败（连续 3 次复测均正常），属上游抖动，代码已带 3 次重试。
- 未验证多任务并发时的写锁排队表现。

## 2026-11-03：0.1.0

### 独立运行与容器入口

- 新增 Windows 手动运行脚本、CLI 逐曲进度和单任务状态查询；不调用模型 API。SIGTERM 转为正常退出，释放本进程写锁；强制终止仍须人工核对锁。
- 新增本地文件存储后端，供 NAS 本机/容器挂载直接保存；保留 SHA-256、写锁、提交快照、清理、去重和隔离恢复协议，无需 fnos-cli 会话。
- 本次 47 项自动化测试通过，包含真实临时文件系统上的本地后端完整迁移/再次去重/隔离恢复、写锁排他创建、冲突保护和越界拒绝，以及 CLI 停止处理和仅在计数变化时输出进度。媒体和外部 API 仍由模拟提供，不消耗服务配额。
- Compose 配置经 `docker compose config` 校验；本机 Docker 引擎未运行，因此未构建或启动镜像，未在 NAS 部署。Linux/NAS 的运行权限、挂载和真实容器链路仍需验收。
- 上一轮实际任务结果：302 条记录，保存219、复用14、未匹配51、音频失败16、缺歌名待确认2。接口报告总数309与提取302的差异仍保留，没有宣称整张歌单全部迁移成功。

## 自动化验证

Windows Python 3.12.14 中运行 `python -m unittest discover -s tests -q`，43 项测试通过。初始交付为 24 项，真实设备联调后增加 7 项适配与安全回归测试，批量处理增加 2 项逐曲提交和授权暂停回归测试，显式首条精确匹配策略增加 2 项测试，音频优先和已提交检查点恢复增加 2 项测试，已知摘要移动校验和跳过已记录失败项增加 2 项测试，繁简规范化及保留版本/名字标记增加 2 项测试，Windows 文件占用有限重试及清理失败保留副本增加 2 项测试。

覆盖 QQ 请求封装、分页与重复页，严格匹配、专辑消歧与人工选择，GD 限流和音质降级，过期 URL 与 HTML 拒绝，媒体检测和标签，上传失败后续跑、校验失败保护、元数据失败不清理、索引恢复、隔离恢复、路径保护。新增覆盖 CLI 裸数组和文本成功响应、文件 API 鉴权回读、拒绝跳转、会话复用显式授权、会话目标不匹配、恢复时固定已展示候选。

## 本次真实环境验证

- QQ 官方 API Key 可用，读取用户提供的真实歌单；接口声明总数与实际提取数不一致，差异与缺失条目保留在本机私有清单，没有宣称完整导出。
- 固定 fnos-cli 0.5.1 成功完成 OAuth PKCE，令牌持久化后执行 system info 和目标目录只读检查。
- FN Connect 公网跳转丢失授权查询参数；改用当前网络可达的内网目标完成授权。登录目标、profile 和存储目录保持一致。
- 实际 CLI 返回文件裸数组、文本写操作提示，已据此修正适配；重复 mkdir 返回失败，确认当前 NAS 的排他创建语义。
- 小文件、21 MiB 文件真实上传与回读 SHA-256 一致；21 MiB 文件移动后再次回读校验成功。测试文件和临时测试目录已清理。
- CLI 的下载 URI 被脱敏，且没有带 Bearer 的文件回读命令。经用户明确授权后，新增本机 DPAPI 会话复用，直接调用 `/ogh/ac/h/multiple-download`；只在内存使用令牌，不导出或记录鉴权 URL。
- Windows 原生 ffprobe 已准备并检测真实 FLAC，Mutagen 已完成实际歌曲标签写入。检测程序来源为 npm `@ffprobe-installer/win32-x64@5.1.0`，下载包按 registry SHA-512 integrity 校验；具体二进制摘要保存在本机忽略目录，不随源码携带。
- 已完成真实歌曲保存到 NAS、最终路径 SHA-256 校验、索引快照和 M3U8 写入；仅在所有元数据保存后清理本任务本地音频。不同版本候选经用户确认后才继续。

## 尚未验证

- Linux 真机、Linux JSON 会话文件与系统密钥环；其他 NAS 版本的接口及安全访问码配置。
- 私密歌单、实际断网后的大文件断点续传、多机器并发争锁。
- 实际批量结果不代表全部曲目可下载或可获得无损；以逐曲报告匹配、资源和上传状态为准。

账号、NAS 地址、目录配置、DPAPI 会话、原始歌单、实际任务报告及下载文件都留在 `.music-bridge/` 忽略目录，未写入跟踪文件。未执行 git add、commit 或 push。
