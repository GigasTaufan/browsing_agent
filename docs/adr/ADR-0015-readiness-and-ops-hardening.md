# ADR-0015: Readiness, request ID, dan hardening operasional

**Status:** Accepted

## Context

`/healthz` hanya membuktikan proses API hidup; Redis yang fail-closed tidak ikut
diperiksa. Compose belum mengatur restart/init/log rotation/healthcheck Redis,
log API tidak memiliki korelasi request, dan robots.txt cache miss tidak melewati
rate limiter domain. Ini adalah sisa backlog operasional M1.

## Decision

- `/healthz` tetap liveness. `/readyz` memeriksa `ping()` Redis bila limiter
  aktif; gagal → 503 `{"status":"not_ready","dependency":"redis"}`.
- Nginx `/healthz/ready` mem-proxy `/readyz`; healthcheck container API memakai
  `/readyz`; API `depends_on` Redis `service_healthy` dan Redis memiliki
  healthcheck `redis-cli ping`.
- Compose menambahkan `restart`, `init`, `no-new-privileges`, log rotation
  `10m`/3 file, dan `mem_limit` referensi. SearXNG memiliki healthcheck tetapi
  tidak memblokir API (fallback pencarian tetap mungkin).
- Middleware menghasilkan `X-Request-ID` 12 hex per request; `api.request`
  mencatat `request_id`. Handler 500 mencatat `api.error` dengan `request_id`
  dan kelas exception, tanpa pesan mentah.
- Robots cache miss memakai `DomainRateLimiter` yang sama sebelum fetch;
  cache hit tidak menambah delay.

## Consequences

- Redis down membuat readiness/healthcheck gagal dan Nginx tidak siap; request
  `ask` sudah fail-closed 503.
- SearXNG down tidak memblokir startup API; kualitas pencarian dapat turun dan
  fallback provider berlaku.
- `mem_limit` adalah nilai referensi; operator harus menyesuaikan dengan host.
- Request ID membantu korelasi log tanpa mencatat pertanyaan/jawaban.
- Test: `tests/test_api.py`, `tests/test_inbound_rate_limit.py`,
  `tests/test_robots.py`, `tests/integration/test_nginx_config.py`,
  `tests/test_compose.py`.
