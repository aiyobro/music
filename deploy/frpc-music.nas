# frpc 代理规则片段 —— 运行在飞牛 NAS 的 /etc/frp/frpc.toml
#
# 完整 frpc 配置见 vps-fnos 仓库的 deployed-state/frpc.toml.NAS，
# 这里只保留 music-bridge 一段，便于本仓库自查公网链路。
#
# 端口约定：remotePort 是 VPS 上的 frp 映射口，落在 frps 的 allowPorts
# 区间（34301-34399）内。映射口被 proxyBindAddr 限制在 127.0.0.1，
# 不直接对公网开放；公网只从 nginx 的 443 进。
#
# 与 nginx 的对应关系：VPS 上 upstream music_backend 指向 127.0.0.1:34311，
# location /music/ 反代过去，且不剥前缀——music-bridge 用 BASE_PATH 自身
# 处理 /music 前缀，前端资源是相对路径，不要在这里或 nginx 侧去前缀。

# music-bridge Web 服务（容器监听 8080，映射到 VPS 34311 反代到 /music/）
[[proxies]]
name = "music-bridge"
type = "tcp"
localIP = "127.0.0.1"
localPort = 8080
remotePort = 34311
