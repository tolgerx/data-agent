---
name: oracle-vps-deploy
description: >-
  Deploy, hot-update, configure, troubleshoot, and verify the DataAgent web demo
  on the Oracle Cloud ARM64 VPS (SSH alias osaka-arm) behind Caddy automatic
  HTTPS at https://data-agent.olgerx.dev. Use when the user asks to deploy or
  update the live server, toggle DEMO_ACCESS_CODE or RATE_LIMIT_RPM, sync
  runtime data (olist.sqlite, .env, replay traces), inspect container/TLS logs,
  or test live HTTPS and unbuffered SSE streaming.
---

# Oracle ARM64 VPS Deployment & Ops (`osaka-arm`)

Runbook for managing the production DataAgent deployment (`https://data-agent.olgerx.dev`) on the Oracle Cloud `linux/arm64` VPS accessed via local SSH alias `osaka-arm` (`~/dataagent`).

Repository deployment files:
- [`docker-compose.yml`](../../../docker-compose.yml)
- [`Dockerfile`](../../../Dockerfile)
- Shared gateway config on VPS: `~/gateway/conf/sites/data-agent.caddy` (`gateway-caddy` container)
- [`deploy/update.sh`](../../../deploy/update.sh)
- [`docs/deploy_oracle_vps.md`](../../../docs/deploy_oracle_vps.md)

---

## Architecture & Safety Guardrails

- **Service topology**:
  - Global reverse proxy `gateway-caddy` runs independently in `~/gateway/` (directory mount `./conf:/etc/caddy:ro`, route file `~/gateway/conf/sites/data-agent.caddy`, external TLS volumes `dataagent_caddy_data` and `dataagent_caddy_config`).
  - `dataagent` joins external network `web_proxy` (plus project `default`) and exposes port `8765` only inside Docker (`expose: ["8765"]`) — zero host port exposure.
  - Persistent bind mounts on `osaka-arm`: `./data:/app/data:ro`, `./workspace:/app/workspace`, `./.env:/app/.env:ro`.
- **Mandatory guardrails**:
  1. **Never remove or alter existing OCI Security List rules** (especially port `8443`, which is reserved on the host/cloud firewall for another service).
  2. **Never print, echo, log, or commit** `.env` values, API keys, or `DEMO_ACCESS_CODE`. When checking `.env` on local or remote hosts, inspect key names only (`cut -d= -f1`).
  3. **Never put `encode zstd gzip` at the Caddy site root or on `@sse`**. Keep compression inside the non-SSE `handle` block in `~/gateway/conf/sites/data-agent.caddy`, and keep `flush_interval -1` on `/api/chat/stream` so SSE chunks flush unbuffered.
  4. **Never pass Windows CRLF (`\r\n`) or PowerShell heredocs into remote `.env`**. Always strip `\r` and append via single-line `printf`.
  5. Keep `data/olist.sqlite`, `.env`, and `workspace/sessions/` gitignored.

---

## 1. Routine Agile Hot-Update (After Pushing to `main`)

Ensure local changes are committed, fast-forward merged to `main`, and pushed to `origin/main` first, then run from PowerShell:

```powershell
ssh -o BatchMode=yes osaka-arm "cd ~/dataagent && bash deploy/update.sh"
```

`deploy/update.sh` runs `git pull --ff-only`, builds and switches `dataagent` with rollback protection while keeping `data/`, `workspace/`, `.env`, and `dataagent_state` intact (the global Caddy gateway is managed separately in `~/gateway/`).

---

## 2. Syncing Untracked Runtime Assets

Before running `scp`, check whether `data\olist.sqlite` and `.env` live in the current worktree or the main repo (`D:\grad-thesis`), because git worktrees do not share gitignored runtime files:

```powershell
Test-Path data\olist.sqlite
Test-Path .env
(Get-ChildItem workspace\eval\agent_cases_v1_deepseek_flash\*.trace.json -ErrorAction SilentlyContinue).Count
```

Upload missing/updated assets to `osaka-arm`:

```powershell
scp -o BatchMode=yes data\olist.sqlite osaka-arm:~/dataagent/data/olist.sqlite
scp -o BatchMode=yes .env osaka-arm:~/dataagent/.env
scp -o BatchMode=yes workspace\eval\agent_cases_v1_deepseek_flash\*.trace.json osaka-arm:~/dataagent/workspace/eval/agent_cases_v1_deepseek_flash/
```

Normalize CRLF and re-append deployment keys if `.env` was re-uploaded:

```powershell
ssh -o BatchMode=yes osaka-arm "sed -i 's/\r$//' ~/dataagent/.env && grep -q '^DOMAIN=' ~/dataagent/.env || printf '\nDEMO_ACCESS_CODE=\nRATE_LIMIT_RPM=20\nDOMAIN=data-agent.olgerx.dev\nTZ=Asia/Shanghai\n' >> ~/dataagent/.env; chmod 600 ~/dataagent/.env"
```

If `data\olist.sqlite` or `.env` was modified, restart `dataagent` so the container picks up changes:

```powershell
ssh -o BatchMode=yes osaka-arm "cd ~/dataagent && docker compose up -d --force-recreate dataagent"
```

---

## 3. Toggling Passcode (`DEMO_ACCESS_CODE`) or Rate Limit

- Enable or update passcode (passwordless when empty `DEMO_ACCESS_CODE=`):

```powershell
ssh -o BatchMode=yes osaka-arm "sed -i 's/^DEMO_ACCESS_CODE=.*/DEMO_ACCESS_CODE=<NEW_CODE>/' ~/dataagent/.env && cd ~/dataagent && docker compose up -d dataagent"
```

- Revert to passwordless mode:

```powershell
ssh -o BatchMode=yes osaka-arm "sed -i 's/^DEMO_ACCESS_CODE=.*/DEMO_ACCESS_CODE=/' ~/dataagent/.env && cd ~/dataagent && docker compose up -d dataagent"
```

- Adjust per-IP rate limit (requests per minute): update `RATE_LIMIT_RPM=<N>` with the same `sed` + `docker compose up -d dataagent` pattern.

---

## 4. Fresh Bootstrap on `osaka-arm`

Only needed on a clean machine without `~/dataagent`:

```powershell
ssh -o BatchMode=yes osaka-arm "git clone https://github.com/tolgerx/data-agent.git ~/dataagent && mkdir -p ~/dataagent/data ~/dataagent/workspace/eval/agent_cases_v1_deepseek_flash ~/dataagent/workspace/sessions ~/dataagent/workspace/runs"
```

Then run Step 2 (`scp` + CRLF-safe `.env` append), check DNS and host ports `80/443`, and start the stack:

```powershell
ssh -o BatchMode=yes osaka-arm "getent ahosts data-agent.olgerx.dev && sudo ss -tlnp | grep -E ':80\b|:443\b' || true"
ssh -o BatchMode=yes osaka-arm "cd ~/dataagent && docker compose up -d --build"
```

---

## 5. Post-Deploy Verification Checklist

Run after any deploy, `.env` change, or Caddyfile edit:

1. **Container health & TLS logs**:

```powershell
ssh -o BatchMode=yes osaka-arm "cd ~/dataagent && docker compose ps && docker logs --tail=30 gateway-caddy && docker compose logs --tail=20 dataagent"
```

Expect `dataagent` `Up ... (healthy)`, `gateway-caddy` `Up`, and Caddy holding/obtaining the `data-agent.olgerx.dev` cert.

2. **Public HTTPS endpoints** (from Windows PowerShell — note `curl.exe -sS -D - -o NUL` uses `GET`, because FastAPI's static `/` route returns `405` on `HEAD`):

```powershell
curl.exe -sS -D - -o NUL https://data-agent.olgerx.dev/
curl.exe -sS https://data-agent.olgerx.dev/api/health
curl.exe -sS https://data-agent.olgerx.dev/api/auth/verify
curl.exe -sS https://data-agent.olgerx.dev/api/replay/cases
```

Expect `HTTP/1.1 200 OK` on `/`, `"status": "ok"` and all configured models `"available": true` on `/api/health`, and `10` cases on `/api/replay/cases`.

3. **Unbuffered SSE streaming check** (pipe JSON via stdin `--data-binary "@-"` so PowerShell 5.1 does not strip double quotes):

```powershell
'{"message":"你好","model":"deepseek-flash","history":[]}' | curl.exe -N -sS -i -X POST https://data-agent.olgerx.dev/api/chat/stream -H "Content-Type: application/json" --data-binary "@-"
```

Verify:
- Response headers include `Content-Type: text/event-stream`, `Cache-Control: no-cache`, `X-Accel-Buffering: no`, `Transfer-Encoding: chunked`, and **no** `Content-Encoding` header.
- Events stream incrementally (`data: {"type": "retrieval", ...}` → `step` → `done`) rather than arriving as a single buffered blob.

*(If `DEMO_ACCESS_CODE` is set, pass `-H "X-Access-Code: <CODE>"` on API checks.)*

---

## 6. Quick Troubleshooting

- **Caddy fails TLS issuance**: Confirm `getent ahosts data-agent.olgerx.dev` resolves to the VPS IP and `sudo ss -tlnp | grep -E ':80\b|:443\b'` shows only Caddy (no stale nginx/apache); inspect `docker logs --tail=60 gateway-caddy` (reload with `docker exec gateway-caddy caddy reload --config /etc/caddy/Caddyfile`).
- **Caddy fails to parse domain or `.env`**: Check `DOMAIN` key has no `\r` (`ssh osaka-arm "python3 -c 'print(any(b\"\\r\" in open(\"/home/ubuntu/dataagent/.env\",\"rb\").read() for _ in [0]))'"`).
- **Live log tailing**: `ssh osaka-arm "cd ~/dataagent && docker compose logs -f --tail=50"`
