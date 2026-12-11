# Oracle Cloud ARM64 VPS 自动 HTTPS 部署指南

适用环境：
- **VPS**：Oracle Cloud 大阪区域 `VM.Standard.A1.Flex`（`linux/arm64`，2C12G，Ubuntu 24.04，已安装 Docker 与 Docker Compose，本地 SSH 别名 `osaka-arm`）
- **域名与网络**：`olgerx.dev`（`.dev` 强制 HTTPS），A 记录已指向 `161.33.14.92`，OCI 安全列表放行 TCP `22 / 80 / 443`（不再对外暴露 `8443`，可在 OCI 安全列表中移除）

---

## 架构与 SSE 流式配置说明

- **自动 HTTPS 反代**：`docker-compose.yml` 内置 `caddy:2-alpine`（原生支持 `linux/arm64`），仅对外映射 `80:80` 与 `443:443`，`dataagent` 服务通过 `expose: ["8765"]` 仅在 Docker 内网监听，不再裸露宿主机端口。
- **TLS 证书持久化**：`caddy_data` 与 `caddy_config` 使用 Docker 命名卷持久化，容器重建不会丢失已签发证书或触发 Let's Encrypt 限流。
- **SSE 不缓冲保障**：`deploy/Caddyfile` 单独匹配 `/api/chat/stream`，配置 `flush_interval -1` 并将 `encode zstd gzip` 限定在非 SSE 的通用 `handle` 块中，确保流式输出逐包实时推送到前端。

---

## 1. 在 VPS 拉取代码并准备目录

```bash
ssh osaka-arm "git clone https://github.com/tolgerx/grad-thesis.git ~/dataagent && mkdir -p ~/dataagent/data ~/dataagent/workspace/eval/agent_cases_v1_deepseek_flash ~/dataagent/workspace/sessions ~/dataagent/workspace/runs"
```

---

## 2. 从本地电脑上传未入库的运行时文件

本地 `.env`、100.7 MB SQLite 数据库及离线回放轨迹不随 Git 同步，在本机 PowerShell 使用 SSH 别名 `osaka-arm` 上传：

```powershell
# 1. 上传 SQLite 业务库与密钥配置
scp D:\grad-thesis\data\olist.sqlite osaka-arm:~/dataagent/data/olist.sqlite
scp D:\grad-thesis\.env osaka-arm:~/dataagent/.env

# 2. （可选）上传 10 个离线回放案例，保留侧栏「离线回放」演示效果
scp D:\grad-thesis\workspace\eval\agent_cases_v1_deepseek_flash\*.trace.json osaka-arm:~/dataagent/workspace/eval/agent_cases_v1_deepseek_flash/
```

---

## 3. 配置公网访问口令、限流与域名（`.env`）

在 VPS 编辑 `~/dataagent/.env`，追加以下配置防止公网扫描刷 API 额度并指定 Caddy 域名：

```ini
DEMO_ACCESS_CODE=换成一个你自己的口令
RATE_LIMIT_RPM=20
DOMAIN=olgerx.dev
TZ=Asia/Shanghai
```

- 不设置 `DEMO_ACCESS_CODE` 时直接免密进入；设置后首次打开网页会弹出极简口令页，并自动按浏览器随机 `X-Client-Id` 隔离每位访客的历史记录。

---

## 4. 校验 DNS / 端口并启动服务

先确认域名解析已生效且宿主机 80/443 未被占用，再构建并启动容器：

```bash
ssh osaka-arm "getent ahosts olgerx.dev && sudo ss -tlnp | grep -E ':80|:443' || true"
ssh osaka-arm "cd ~/dataagent && docker compose up -d --build && docker compose logs -f caddy"
```

看到 Caddy 日志提示证书签发成功（`certificate obtained successfully`）后，按 `Ctrl+C` 退出日志，即可直接通过浏览器访问：

- `https://olgerx.dev`

---

## 5. 以后每次敏捷更新（一行命令）

本地推送到 GitHub `main` 后，数据卷（`data/`、`workspace/`、`caddy_data`）与 `.env` 均保留不变，在本机一行命令即可完成线上热更新：

```bash
ssh osaka-arm "cd ~/dataagent && bash deploy/update.sh"
```
