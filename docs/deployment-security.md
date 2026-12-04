# Deployment security / 部署安全

How the service is meant to run in production, and the settings that go with it.
本文说明生产环境的推荐部署方式及相关配置。

## 1. Network exposure / 网络暴露面

- `docker-compose.yml` publishes the port on **`127.0.0.1:8505` only**. Docker's published
  ports bypass ufw and Windows Firewall, so `0.0.0.0` would expose the service to the LAN
  (and, with `PROXY_COUNT=1`, let anyone forge `X-Forwarded-For` to dodge rate limits).
  compose 默认只在 `127.0.0.1:8505` 发布端口；Docker 发布的端口会绕过 ufw / Windows 防火墙。
- **Even tighter:** publish no port at all and let cloudflared reach the container on the
  Docker network:
  更进一步：不发布任何端口，让 cloudflared 通过 Docker 网络访问容器：

  ```bash
  QR_PUBLISH_PORT=false ./scripts/deploy_local.sh redeploy   # adds docker-compose.internal.yml
  docker network connect qrnetwork <cloudflared-container>
  ```

  and point the tunnel ingress at `http://qr-service:8080` instead of `http://127.0.0.1:8505`.
  Only do this when cloudflared itself runs as a container; a cloudflared service on the host
  needs the loopback port. 仅当 cloudflared 以容器运行时适用；宿主机上的 cloudflared 需要保留回环端口。

## 2. Public vs. signing endpoints / 公开接口与签名接口分离

The private signing key lives in the same process as the public `/generate`. Keep `/sign`
off the internet so a problem on the public side cannot reach signing:
私钥与公开的 `/generate` 在同一进程中，应让 `/sign` 不经公网访问：

1. **Cloudflare Tunnel ingress** – publish only the public, read-only paths
   (cloudflared `config.yml`; rules are matched top to bottom):
   只放行公开的只读接口：

   ```yaml
   ingress:
     - hostname: qr.example.com
       path: ^/(generate|gs1/digital-link|verify|health|docs/?|apispec\.json|static/.*|\.well-known/qr-signing-keys\.json)?$
       service: http://127.0.0.1:8505      # or http://qr-service:8080, see section 1
     - hostname: qr.example.com
       service: http_status:404           # /sign, /metrics and anything else
     - service: http_status:404
   ```

2. **App-side switch** – set `SIGN_INTERNAL_ONLY=true` in `.env`: `/sign` then answers 404 to
   any request that came through a proxy (it carries `Cf-Connecting-Ip` / `X-Forwarded-For`),
   so it stays internal even if the ingress rule is changed by mistake.
   应用侧开关：`SIGN_INTERNAL_ONLY=true` 时，经过代理的 `/sign` 请求一律 404。
3. **Internal callers** – n8n (container) joins the network and calls the service directly:
   内部调用方（如 n8n 容器）加入同一网络直接调用：

   ```bash
   docker network connect qrnetwork onedp-wf
   docker network connect qrnetwork onedp-wf-worker
   # n8n HTTP node: POST http://qr-service:8080/sign
   ```

   An external caller such as SAP that must sign over the internet goes through a separate
   hostname protected by **Cloudflare Access** (service token), not the public hostname;
   in that case leave `SIGN_INTERNAL_ONLY=false`.
   SAP 等外部系统若必须经公网签名，请使用受 Cloudflare Access（Service Token）保护的独立域名，此时不要开启 `SIGN_INTERNAL_ONLY`。

### Signing allowlist and per-caller tokens / 签名白名单与独立调用凭据

- `SIGNING_ALLOWED_HOSTS=id.gs1.org,qr.example.com` – `/sign` refuses other hosts and
  `/verify` (and the MCP tool) report `host not allowed` for them, so a leaked API key cannot
  produce "genuine" codes for a phishing domain. The service logs a warning while it is unset.
  未设置时启动日志会告警。
- One API key per calling system, labelled, so logs show who signed and one key can be
  revoked alone:
  每个调用方一个带标签的 key：

  ```bash
  python scripts/gen_api_key.py secrets/n8n.apikey n8n
  # Add the printed entry: SIGNING_CALLERS=default:scrypt$...,n8n:scrypt$...
  ```

  Tokens are stored as scrypt hashes. The old `SIGNING_API_KEY_HASHES` (SHA-256) is no longer
  accepted: startup fails with a hint until every caller has a new token in `SIGNING_CALLERS`.
  旧的 `SIGNING_API_KEY_HASHES` 不再支持，需为每个调用方重新生成 token。

## 3. Rate limiting at the edge / 在 Cloudflare 边缘限流

The in-app limiter (per process, in memory) is the fallback. The main line of defence is a
Cloudflare **WAF rate limiting rule** (Security → WAF → Rate limiting rules):
应用内限流只是兜底，主防线是 Cloudflare 的限流规则：

| Field | Value |
|---|---|
| If incoming requests match | `http.host eq "qr.example.com" and starts_with(http.request.uri.path, "/generate")` |
| Characteristics | IP |
| Rate | 60 requests / 1 minute (slightly above the app's 50/min) |
| Action | Block, 1 minute (or Managed Challenge for browsers) |

Cloudflare blocks before requests reach the tunnel, so floods never cost CPU or memory here.
Clients that respect `Retry-After` (sent on the app's 429s) back off by themselves.

## 4. Deploying the CI-built image / 部署 CI 构建的镜像

`.github/workflows/image.yml` builds the image on every push to `main` and every `v*` tag,
pushes it to `ghcr.io/foodsaid/qrbarcode` with an SBOM and SLSA provenance, scans the pushed
digest with Trivy and signs it with cosign (keyless). Deploy that digest so the image that was
scanned is the image that runs:
CI 构建、扫描、签名后按 digest 部署，保证上线的就是扫描过的镜像：

```bash
# digest from the workflow run summary
make docker-pull REF=ghcr.io/foodsaid/qrbarcode@sha256:<digest>
```

`pull` refuses tags (digests only) and verifies the cosign signature against this repository's
workflow before deploying; `rollback` and the local `deploy` build keep working as before.
Needs [cosign](https://docs.sigstore.dev/cosign/system_config/installation/) on the host.
If the GHCR package is private, run `docker login ghcr.io` first (or make the package public
under the repository's Packages settings).

Offline host / 离线主机:

```bash
docker pull ghcr.io/foodsaid/qrbarcode@sha256:<digest>
docker save ghcr.io/foodsaid/qrbarcode@sha256:<digest> | gzip > qr-service.tar.gz
# on the target: gunzip -c qr-service.tar.gz | docker load, then tag it qr-service:stable
```

## 5. Observability / 可观测性

- `LOG_FORMAT=json` (compose default): one JSON object per line for app and access logs,
  each with `request_id`. The ID is the caller's `X-Request-ID` (if plain), else Cloudflare's
  `Cf-Ray`, else a new one, and is returned in the `X-Request-ID` response header.
  `LOG_FORMAT=text` keeps the classic format with `[request_id]`.
- `/metrics` is Prometheus text format and **internal only** (404 through a proxy):
  `qr_http_requests_total{endpoint,status}`, `qr_render_seconds{type}`, `qr_build_info`.
  Scrape it from the host (`http://127.0.0.1:8505/metrics`) or from the qrnetwork network.
