# Runbook Operasional — browsing_agent

Panduan deploy dan pemulihan untuk operator. Bahasa: Indonesia.

## 1. Topologi Deploy

```
docker compose up -d --build
```

Semua service aktif pada `docker compose up`; tidak perlu mengaktifkan profile.
Untuk staging sebagai stack terpisah di host yang sama, gunakan project name dan port berbeda:
`COMPOSE_PROJECT_NAME=browsing-agent-staging NGINX_PORT=8081 docker compose up -d --build`.
Hentikan staging dengan `COMPOSE_PROJECT_NAME=browsing-agent-staging docker compose down`.

| Service | Image | Jaringan | Fungsi |
|---------|-------|----------|--------|
| `api` | build lokal (Dockerfile) | backend, egress | FastAPI agent (port 8000, internal) |
| `nginx` | nginx:alpine + template | backend, egress | Ingress :8080 — UI statis, `/api/`, `/ui-api/` |
| `searxng` | searxng/searxng | egress | Search engine JSON API (metasearch Google/Bing/dll) |
| `redis` | redis:7-alpine | backend | Rate limit per API key (fail-closed) |

- Port host mengikuti `NGINX_PORT` (template 8080; staging 8081). Port 8000 tidak dipublish (by design).
- `egress` = jaringan dengan akses internet; `backend` = internal-only.
- Nginx menyuntik `UI_TO_API_KEY` ke header `/ui-api/*` (ADR-0003, ADR-0009) — key tidak pernah ke browser.

## 2. Prosedur Deploy / Upgrade

1. `git pull` di mesin deploy.
2. `docker compose up -d --build` (api di-rebuild; nginx re-resolve otomatis ≤10s).
3. Verifikasi: `curl --fail-with-body http://localhost:8080/healthz/ready` → `{"status":"ready"}` (proxy ke API `/readyz`, termasuk ping Redis); `curl http://localhost:8080/healthz`
   hanya menandakan Nginx hidup; `docker compose ps` semua Up (Redis healthy).
4. Smoke UI: `curl --fail-with-body -X POST http://localhost:8080/ui-api/v1/ask -H 'Authorization: Bearer <UI_API_KEY>' -H 'Content-Type: application/json' -d '{"question":"Apa perkembangan terbaru energi surya?"}'` → jawaban + citations; tanpa header = 401.
   Smoke metrics: `curl --fail-with-body -H 'Authorization: Bearer <API_KEY>' http://localhost:8080/api/metrics`.

Rollback: `git checkout <tag sebelumnya>` lalu ulang langkah 2.

Staging terpisah di host yang sama menggunakan perintah di atas; smoke ke `http://localhost:8081/`.
Project name berbeda memberi container/network terpisah. `.env` shared; gunakan key staging berbeda bila
perlu isolasi akses lebih ketat.

Mount aset memakai SELinux shared `:z`. Tes Nginx hanya me-mount salinan sementara;
menjalankan pytest tidak mengganti label frontend/config stack lokal yang sedang berjalan.

## 4. Kredensial & Environment

Wajib di `.env` (gitignored): `MODELHUB_API_KEY` (atau kredensial Azure), `API_ALLOWED_KEYS`,
`UI_API_KEY`, `UI_TO_API_KEY`. `config.py` memvalidasi semuanya saat startup (fail-fast);
kedua key UI harus tercantum di `API_ALLOWED_KEYS`. Variabel operasional lain juga wajib — lihat `.env.example`.

Secret yang diterbitkan aplikasi (`API_ALLOWED_KEYS`, `UI_API_KEY`, `UI_TO_API_KEY`,
`SEARXNG_SECRET`) harus minimal 32 karakter, minimal 8 karakter unik, dan bukan
placeholder. Kredensial provider (`MODELHUB_API_KEY`, `AZURE_OPENAI_API_KEY`) hanya
dicek bukan placeholder karena panjangnya ditentukan provider. Startup menolak nilai
template `.env.example`; secret aplikasi yang pendek harus dirotasi.

`UI_API_KEY` dan `UI_TO_API_KEY` juga harus memakai karakter aman
`[A-Za-z0-9._~+/=-]` agar tidak menyuntik konfigurasi Nginx.

Rotasi `UI_API_KEY` mengubah akses UI: tambahkan nilai baru ke `API_ALLOWED_KEYS`,
hapus nilai lama dari daftar itu, ganti `UI_API_KEY` di `.env`, lalu
`docker compose up -d --force-recreate nginx api`; pengguna memasukkan kunci baru
di form. Rotasi `UI_TO_API_KEY` (service Nginx→API) juga memerlukan recreate `nginx`
dan `api`. Key lama tetap berlaku untuk `/api/v1/ask` dan `/api/metrics` selama
masih tercantum di `API_ALLOWED_KEYS`, jadi penghapusan dari daftar adalah bagian
wajib dari rotasi. Tidak perlu redeploy frontend (key tidak pernah ada di aset statis).

## 4. Observability

- **Health**: `GET /healthz` (liveness Nginx/API) dan `GET /healthz/ready` (200 hanya jika API `/readyz` dan Redis ping berhasil — dipakai healthcheck container); `docker compose ps`.
- **Tracing**: experiment MLflow yang sudah ada dipilih lewat `MLFLOW_EXPERIMENT_ID` (default template `1`); aplikasi tidak membuat experiment.
  Proses host memakai `MLFLOW_TRACKING_URI=http://localhost:5000`. `MLFLOW_CONTAINER_TRACKING_URI` harus alamat yang dapat dijangkau container: `host.docker.internal:5000` atau IP/hostname server MLflow. API Compose memakai `MLFLOW_CONTAINER_TRACKING_URI=http://host.docker.internal:5000`; alias `host.docker.internal:host-gateway` disetel Compose, dan server MLflow harus mengizinkan `host.docker.internal:5000` di `MLFLOW_SERVER_ALLOWED_HOSTS`.
  Setiap request agent menghasilkan satu root span `browsing_agent.request` dengan child spans LangGraph/model dan `browse_tool`. Atribut `search.provider`/`search.fallback_used` ditempel pada trace aktif; search bukan span tersendiri.
  Inputs/outputs root berisi teks pertanyaan dan jawaban akhir mentah (selain jumlah karakter dan metadata citation). Batasi akses dan retensi trace karena dapat memuat data pengguna.
- **Log operasional**: stderr container api berisi JSON lines dari `oplog`
  (`api.request`: `request_id`, `outcome`, `status`, `duration_ms`; `api.error`: `request_id`, kelas exception; `rate_limit.redis_error`):
  `docker compose logs api | grep '"event"'`. Header respons `X-Request-ID` memakai ID yang sama.
- **Metrik**: `curl -H 'Authorization: Bearer <API_KEY>' http://localhost:8080/api/metrics` (route khusus di Nginx, bukan prefix `/api/`)
  → counter `browsing_agent_requests_total{outcome}` + ringkasan durasi; tanpa/keliru key = 401 (ADR-0010, ADR-0013).
- **Log aplikasi**: `docker compose logs api` (UX print + uvicorn access log).

## 5. Kegagalan Umum & Pemulihan

### DuckDuckGo diblokir DNS (filter "Trust Positive")
Gejala: search gagal dengan TLS/hostname error; log `[Search Tool]` error.
Aksi: set `SEARCH_PROVIDER=searxng` di `.env` (atau biarkan fallback aktif —
`SEARCH_FALLBACK_ENABLED` di `.env`, template true). Verifikasi SearXNG:
`docker compose exec -T api python -c "import urllib.request; print(urllib.request.urlopen('http://searxng:8080/search?q=test&format=json', timeout=5).read(200).decode())"`.

### 413 request_too_large
Gejala: `POST /api/v1/ask` membalas **413** `request_too_large` atau Nginx menolak
body sebelum API. Aksi: kecilkan payload; batas API `MAX_REQUEST_BYTES` (default
16384 byte) dan Nginx `client_max_body_size 16k` harus selaras.

### Redis down
Gejala: `rate_limit.redis_error` di log; `POST /api/v1/ask` membalas **503**
`dependency_unavailable` (fail-closed, ADR-0006). `/healthz` tetap 200, tetapi
`/healthz/ready` membalas 503 dan container API/Nginx berstatus unhealthy.
Aksi: `docker compose restart redis`.

### Metrik menunjukkan 503 dependency_unavailable
Gejala: Redis tidak terjangkau; API fail-closed. Aksi: `docker compose restart redis`
(lihat bagian Redis down).

### Nginx 502 setelah rebuild api
Gejala: 502 beberapa detik setelah `docker compose up -d --build api`.
Normal: resolver Docker DNS re-resolve ≤10s (valid=10s) — tunggu saja.
Jika 502 persisten: `docker compose restart nginx`, cek `docker compose logs nginx`.

### MLflow unreachable
Gejala: log `[Tracing]` error saat startup; traces tidak muncul.
Aksi: tracing bersifat non-fatal — agent tetap jalan. Cek konektivitas
`MLFLOW_TRACKING_URI`; atau set `MLFLOW_TRACING_ENABLED=false` untuk mematikan.

### 429 dari API
- `rate_limited`: key tersebut mencapai `RATE_LIMIT_REQUESTS_PER_MINUTE` (default 10/menit) — naikkan limit di `.env` jika perlu.
- `server_busy`: konkurensi penuh (`MAX_CONCURRENT_AGENT_RUNS`, default 4) — naikkan hanya jika resource memadai (setiap run memakai Chrome/LLM call).

### 504 request_timeout
Gejala: API membalas `504` JSON `request_timeout` setelah deadline `AGENT_REQUEST_TIMEOUT` (120 detik);
Nginx menunggu hingga 190 detik dan dapat mengembalikan 504 miliknya sendiri (body berbeda) jika batas itu terlampaui.
Aksi: cek LLM/fetch yang lambat; naikkan deadline hanya jika resource memadai,
lalu selaraskan `proxy_read_timeout`/`proxy_send_timeout` Nginx (ADR-0014).

### Selenium/Chrome di container
Gejala: fallback browser gagal; `[Browser Fetcher]` error.
Aksi: pastikan image api di-build dari Dockerfile terbaru (chromium + chromedriver
pre-installed). Fallback browser hanya untuk halaman JS-heavy — mayoritas fetch via HTTP.
`BROWSER_PAGE_LOAD_TIMEOUT` (30 detik) membatasi page load/script dan di-clamp ke sisa deadline.

### Egress proxy gagal
Gejala: fetch/browser gagal atau API membalas 500; LLM/SearXNG/MLflow tetap berjalan.
Aksi: proxy egress start lazy di `127.0.0.1` dan gagal start berarti fail-closed.
Cek log container, pastikan port lokal tidak diblokir, lalu restart `api`.
Jangan menonaktifkan proxy; DNS pinning bergantung padanya (ADR-0012).

### robots.txt error
Dikendalikan `ROBOTS_FAIL_OPEN` (ADR-0004): `true` (default) = izinkan saat robots.txt
gagal di-fetch (non-404); `false` = tolak. 404 selalu diizinkan (RFC 9309).

## 6. Alert Minimum & Insiden

### Ambang alert (proposal)

| Sinyal | Ambang awal | Aksi |
|---|---|---|
| `/healthz/ready` | gagal 2 interval berturut-turut | Cek `api`/Redis, `docker compose ps`, log `api.error` |
| 5xx API | >2% selama 5 menit | Cek `api.error`, MLflow, dependency LLM |
| `outcome="timeout"` | >0 dalam 15 menit | Cek LLM/fetch lambat, apakah deadline 120s terlewati |
| `rate_limit.redis_error` | ada | Cek Redis, readiness, fail-closed 503 |
| Disk/log | >80% atau log rotation gagal | Bersihkan log, cek `max-size`/`max-file` |

### Checklist insiden

1. Tentukan dampak: UI/API, auth, rate limit, atau kualitas jawaban.
2. Catat `X-Request-ID`/`request_id`; jangan salin pertanyaan atau kredensial ke tiket.
3. Cek `/healthz/ready`, `docker compose ps`, metrik `outcome`, dan log `api.error`.
4. Jika rilis terakhir penyebabnya, rollback ke tag sebelumnya dan jalankan smoke.
5. Catat timeline, penyebab, dan tindakan; tambahkan item backlog bila perlu.

## 7. Laporan Kualitas

Quality gate wajib hijau sebelum deploy:
```
uv run --no-sync ruff check . && uv run --no-sync ruff format --check . \
  && uv run --no-sync mypy . \
  && uv run --no-sync python -m pytest tests/ -q --cov --cov-fail-under=84
```
CI (GitHub Actions / GitLab CI) menjalankan hal yang sama pada setiap push,
mengunggah `coverage.xml` sebagai artifact, dan menjalankan job `eval` terpisah
dengan grup dependency `eval` (`pytest` evaluasi + `python -m evals validate`).

## 8. Rilis Otomatis

Push tag `vX.Y.Z` memicu workflow rilis. Sebelum tag:

```bash
uv run --no-sync python scripts/check_release.py --tag vX.Y.Z
```

Workflow membangun image, memindai `CRITICAL,HIGH` dengan Trivy (blocking),
membuat SBOM SPDX, mendorong image ke registry, dan membuat release notes dari
`CHANGELOG.md`. Rincian registry, kebijakan kerentanan, dan rollback ada di
`docs/RELEASE.md`.
