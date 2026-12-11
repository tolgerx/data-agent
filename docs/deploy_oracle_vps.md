# Oracle Cloud ARM64 VPS Docker Compose 部署指南

适用环境：Oracle Cloud 大阪区域 `VM.Standard.A1.Flex`（`linux/arm64`，2C12G，Ubuntu 24.04，已安装 Docker 与 Docker Compose，OCI 安全列表已放行 `22 / 443 / 8443`，无自定义域名）。

---

## 1. 在 VPS 拉取代码并准备目录

```bash
git clone https://github.com/tolgerx/grad-thesis.git ~/dataagent
cd ~/dataagent
mkdir -p data workspace/eval/agent_cases_v1_deepseek_flash workspace/sessions workspace/runs
```

---

## 2. 从本地电脑上传未入库的运行时文件

本地 `.env`、100.7 MB SQLite 数据库及离线回放轨迹不随 Git 同步，请在本机 PowerShell 执行一次上传：

```powershell
# 1. 上传 SQLite 业务库与密钥配置（将 <VPS_IP> 替换为实际公网 IP）
scp D:\grad-thesis\data\olist.sqlite ubuntu@<VPS_IP>:~/dataagent/data/olist.sqlite
scp D:\grad-thesis\.env ubuntu@<VPS_IP>:~/dataagent/.env

# 2. （可选）上传 10 个离线回放案例，保留侧栏「离线回放」演示效果
scp D:\grad-thesis\workspace\eval\agent_cases_v1_deepseek_flash\*.trace.json ubuntu@<VPS_IP>:~/dataagent/workspace/eval/agent_cases_v1_deepseek_flash/
```

---

## 3. 配置公网访问口令与限流（`.env`）

在 VPS 编辑 `~/dataagent/.env`，建议追加以下配置防止公网扫描刷 API 额度：

```ini
DEMO_ACCESS_CODE=换成一个你自己的口令
RATE_LIMIT_RPM=20
APP_PORT=8443
TZ=Asia/Shanghai
```

- 不设置 `DEMO_ACCESS_CODE` 时直接免密进入；设置后首次打开网页会弹出极简口令页，并自动按浏览器随机 `X-Client-Id` 隔离每位访客的历史记录。

---

## 4. 启动服务（原生 ARM64 多阶段构建）

```bash
cd ~/dataagent
docker compose up -d --build
docker compose logs -f dataagent
```

出现 `Uvicorn running on http://0.0.0.0:8765` 后，即可直接访问：

- `http://<VPS_IP>:8443`（无需额外开端口，直接复用已放行的 `8443`）

---

## 5. 以后每次敏捷更新（一行命令）

代码推送到 GitHub `main` 后，数据（`data/`、`workspace/`）与 `.env` 均通过挂载卷持久保留，在 VPS 执行：

```bash
cd ~/dataagent && bash deploy/update.sh
```

全程只重编发生变动的代码与前端静态包，历史会话与数据库不受影响。

---

## 6. （可选）无域名启用 `443` HTTPS

若答辩或分享给导师需要 `https://` 且不买域名，可在同一台机器借助 `sslip.io` + Caddy 反代 `443` 端口（把 `docker-compose.yml` 中的端口改为仅监听本机 `127.0.0.1:8765:8765`，或保留 `8443` 并在宿主机运行 Caddy）：

```caddyfile
<将IP的点换成横杠，如 1-2-3-4>.sslip.io {
    reverse_proxy 127.0.0.1:8765 {
        flush_interval -1
    }
}
```
