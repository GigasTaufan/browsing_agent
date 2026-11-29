# ADR-0013: Kunci akses UI dan autentikasi metrics

**Status:** Accepted

## Context

ADR-0009 memisahkan `UI_API_KEY` (browser) dan `UI_TO_API_KEY` (service), tetapi
implementasi tidak pernah menegakkan `UI_API_KEY`: `/ui-api/` menerima siapa pun
yang dapat menjangkau Nginx. `/metrics` juga dapat dibaca tanpa autentikasi.
Audit 2026-11-28 mencatat keduanya sebagai SEC-03 dan temuan metrics.

## Decision

- Nginx menolak `/ui-api/*` dengan HTTP 401 JSON bila
  `Authorization` bukan `Bearer ${UI_API_KEY}`. Setelah validasi, Nginx tetap
  menyuntik `Authorization: Bearer ${UI_TO_API_KEY}` ke API.
- UI statis menampilkan field “Kunci akses”; operator memasukkannya per sesi.
  Kunci dikirim sebagai bearer, tidak ditanamkan di HTML/JavaScript, dan tidak
  disimpan di storage browser.
- `UI_API_KEY` dan `UI_TO_API_KEY` dibatasi ke karakter
  `[A-Za-z0-9._~+/=-]` agar aman diinterpolasi ke konfigurasi Nginx.
- `/metrics` memakai autentikasi bearer yang sama dengan `API_ALLOWED_KEYS`.
  Nginx `/api/metrics` meneruskan header `Authorization`. `/healthz` dan
  `/healthz/ready` tetap publik.

## Consequences

- Akses UI tanpa kunci ditutup; kunci tetap **bersama**, bukan identitas per
  pengguna, sehingga rotasi `UI_API_KEY` mengharuskan pengguna memasukkan kunci
  baru. Hapus nilai lama dari `API_ALLOWED_KEYS` saat rotasi; selama masih
  terdaftar, key lama tetap berlaku untuk `/api/v1/ask` dan `/api/metrics`.
- Scraper metrics harus mengirim bearer key; request tanpa/keliru key mendapat 401.
- Pembatasan ingress dan TLS di depan Nginx tetap wajib.
- Test: `tests/integration/test_nginx_config.py`, `tests/test_api.py`,
  `tests/test_frontend.py`, `tests/test_config.py`.
