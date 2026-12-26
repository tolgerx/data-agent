# Oracle Cloud ARM64 VPS 自动 HTTPS 部署指南

适用环境：
- **VPS**：Oracle Cloud 大阪区域 `VM.Standard.A1.Flex`（`linux/arm64`，2C12G，Ubuntu 24.04，已安装 Docker 与 Docker Compose，本地 SSH 别名 `osaka-arm`）
- **域名与网络**：`data-agent.olgerx.dev`（`.dev` 强制 HTTPS），A 记录已指向 `161.33.14.92`，OCI 安全列表放行 TCP `22 / 80 / 443`（`dataagent` 仅在 Docker 内网 `8765` 监听，不占用也不改动宿主机及 OCI 安全列表现有的 `8443` 等规则）

---

## 架构与 SSE 流式配置说明

- **自动 HTTPS 反代**：全局反代已解耦至独立目录 `~/gateway/`（容器 `gateway-caddy`，目录挂载 `./conf:/etc/caddy:ro`，本站点路由在 `~/gateway/conf/sites/data-agent.caddy`）。`dataagent` 接入外部网络 `web_proxy`，仅通过 `expose: ["8765"]` 在 Docker 内网监听。
- **TLS 证书持久化**：`~/gateway/` 复用外部命名卷 `dataagent_caddy_data` 与 `dataagent_caddy_config`，容器重建不会丢失已签发证书或触发 Let's Encrypt 限流。
- **SSE 不缓冲保障**：`~/gateway/conf/sites/data-agent.caddy` 单独匹配 `/api/chat/stream`，配置 `flush_interval -1` 并将 `encode zstd gzip` 限定在非 SSE 的通用 `handle` 块中，确保流式输出逐包实时推送到前端。

---

## 1. 在 VPS 拉取代码并准备目录

```powershell
ssh osaka-arm "git clone https://github.com/tolgerx/data-agent.git ~/dataagent && mkdir -p ~/dataagent/data ~/dataagent/workspace/eval/agent_cases_v1_deepseek_flash ~/dataagent/workspace/sessions ~/dataagent/workspace/runs"
```

---

## 2. 从本地电脑上传未入库的运行时文件

本地 `.env`、100.7 MB SQLite 数据库及离线回放轨迹不随 Git 同步，在本机 PowerShell 使用 SSH 别名 `osaka-arm` 上传：

```powershell
# 1. 上传 SQLite 业务库与密钥配置
scp data\olist.sqlite osaka-arm:~/dataagent/data/olist.sqlite
scp .env osaka-arm:~/dataagent/.env

# 2. （可选）上传 10 个离线回放案例，保留侧栏「离线回放」演示效果
scp workspace\eval\agent_cases_v1_deepseek_flash\*.trace.json osaka-arm:~/dataagent/workspace/eval/agent_cases_v1_deepseek_flash/
```

---

## 3. 清理换行符并写入域名、限流与访问口令（`.env`）

使用单行 `sed` + `printf` 消除 Windows `\r\n` 换行符风险（避免 `.env` 的 `DOMAIN=` 带 `\r` 导致 Caddy 无法匹配域名）；`DEMO_ACCESS_CODE=` 留空表示免密直接进入，如需加口令随时填入并重启容器即可：

```powershell
ssh osaka-arm "sed -i 's/\r$//' ~/dataagent/.env && printf '\nDEMO_ACCESS_CODE=\nRATE_LIMIT_RPM=20\nDOMAIN=data-agent.olgerx.dev\nTZ=Asia/Shanghai\n' >> ~/dataagent/.env && chmod 600 ~/dataagent/.env"
```

---

## 4. 校验 DNS / 端口并启动服务

先确认域名解析已生效且宿主机 80/443 未被占用，再构建并启动容器：

```powershell
ssh osaka-arm "getent ahosts data-agent.olgerx.dev && sudo ss -tlnp | grep -E ':80\b|:443\b' || true"
ssh osaka-arm "cd ~/dataagent && docker compose up -d --build && docker logs -f gateway-caddy"
```

看到 Caddy 日志提示证书签发成功（`certificate obtained successfully`）后，按 `Ctrl+C` 退出日志，即可直接通过浏览器访问：

- `https://data-agent.olgerx.dev`

---

## 5. 以后每次敏捷更新（一行命令）

本地推送到 GitHub `main` 后，数据卷（`data/`、`workspace/`、`dataagent_state`）与 `.env` 均保留不变，在本机一行命令即可完成线上热更新（不会影响独立网关 `~/gateway/`）：

```powershell
ssh osaka-arm "cd ~/dataagent && bash deploy/update.sh"
```


### 线上会话、查询额度与恢复

- 后端以部署用户的 UID/GID 运行，业务库、旧工作区和口令配置只读挂载。新会话和额度写入 `dataagent_state` 卷。公开 API 只访问新卷。
- 访客 Cookie 有效期为 30 天。会话和聊天响应禁用 HTTP 缓存。在线执行轨迹默认不写文件，短期调试可设置 `WEB_TRACE_RETENTION_HOURS`。
- `DAILY_LLM_LIMIT` 限制每日接收的查询和自动命名，`DAILY_MODEL_CALL_LIMIT` 限制发往上游的实际请求数，默认 300 次。统计按 UTC 日并保存在卷内。每次聊天默认最多 12 次上游请求、120 秒、每次最多 4096 输出 token。对应配置项为 `MAX_MODEL_CALLS_PER_CHAT`、`CHAT_TIMEOUT_SECONDS`、`MAX_MODEL_OUTPUT_TOKENS`。上游账户可按实际预算另设消费上限或告警。
- 更新脚本先构建 `dataagent` 镜像，再切换服务并等待应用健康检查；切换失败时尝试恢复上一份 `dataagent` 镜像。如需修改路由请编辑 `~/gateway/conf/sites/data-agent.caddy` 并通过 `docker exec gateway-caddy caddy validate/reload --config /etc/caddy/Caddyfile` 重载。应用健康检查验证本地依赖，发布后还应检查一次实时问数。
