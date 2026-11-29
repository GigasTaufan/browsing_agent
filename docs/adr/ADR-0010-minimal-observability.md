# ADR-0010: Observability minimal tanpa dependency baru

**Status:** Accepted

## Context

Deployment satu host Compose (intranet), tanpa Prometheus/Grafana. Yang dibutuhkan:
menjawab "berapa request, berapa gagal, berapa lama" tanpa menambah service.

## Decision

- `oplog` mencatat satu event JSON per request final (`api.request`) berisi `status`,
  `duration_ms`, dan `key_hash`; semua kegagalan disimpan di `app.state` dengan alasan
  terpisah agar dapat dibaca tanpa log (401 tidak dibedakan per-alasan).
- `/metrics` menyajikan format eksposisi Prometheus yang hand-written: counter
  `browsing_agent_requests_total{outcome}` dan `browsing_agent_request_duration_seconds`
  (ringkasan `count`/`sum`/`max`). Endpoint publik (tanpa auth) seperti `/healthz`.

## Consequences

- Tanpa dependency; format cukup untuk `curl`/scrape sederhana. Tidak ada histogram
  bucket (cukup min/max/avg) — upgrade ke `prometheus_client` bila butuh persentil.
- Metrik in-process: hilang saat restart (cukup untuk intranet satu host).

## Amendment 2026-11-28

Audit M0 mengoreksi dua klaim pada Decision yang tidak sesuai implementasi:

- `api.request` tidak memuat `key_hash`. Field aktual: `outcome`, `status`, dan
  `duration_ms`.
- Alasan kegagalan tidak disimpan terpisah di `app.state`. `/metrics` menghitung
  outcome (`ok`, `ok_no_citations`, `unauthorized`, `overlong`, `rate_limited`,
  `server_busy`, `dependency_unavailable`, `error`).

Keputusan lain—tanpa dependency baru, metrik in-process, dan `/metrics` tanpa auth—
tetap berlaku. Menambahkan `key_hash` atau menyimpan alasan kegagalan per request
memerlukan ADR baru.

## Amendment 2026-11-29

`/metrics` kini memerlukan bearer key yang terdaftar di `API_ALLOWED_KEYS`. Nginx
`/api/metrics` meneruskan `Authorization`; request tanpa/keliru key mendapat 401.
Pernyataan “`/metrics` tanpa auth” pada amendment sebelumnya digantikan. `/healthz`
dan `/healthz/ready` tetap publik.

## Amendment 2026-11-29 (request ID)

Middleware API menghasilkan `X-Request-ID` per request. Event `api.request`
memuat `request_id`; handler 500 mencatat `api.error` dengan `request_id` dan
kelas exception (tanpa pesan mentah). Lihat ADR-0015.
