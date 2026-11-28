# ADR-0012: Egress proxy lokal dengan DNS pinning

**Status:** Accepted

## Context

ADR-0011 memvalidasi redirect HTTP/robots dan URL final browser, tetapi browser
masih dapat membuat request lewat JavaScript, meta-refresh, 3xx, atau subresource.
Selain itu `httpx` dan Chromium me-resolve DNS sendiri setelah guardrail memeriksa
alamat, sehingga DNS rebinding masih mungkin terjadi. Slice B menutup jalur
HTTP(S) tersebut tanpa menambah dependency.

## Decision

- `policy/egress.py` menjalankan proxy HTTP/HTTPS lokal di `127.0.0.1` dengan port
  ephemeral. Proxy menangani request HTTP absolute-form dan `CONNECT`.
- `resolve_url_target` memvalidasi skema/domain/path/host, me-resolve A/AAAA
  **sekali**, menolak bila tidak ada alamat atau ada alamat privat, lalu
  mengembalikan satu IP publik.
- Proxy connect ke IP hasil validasi (DNS pinning); tidak me-resolve ulang.
- `httpx` memakai proxy dengan `trust_env=False`; Chrome memakai `--proxy-server`,
  `--proxy-bypass-list=<-loopback>`, dan `--disable-quic`.
- Semua request/subresource/redirect browser lewat proxy; target privat/metadata
  ditolak sebelum koneksi.
- Proxy dimulai lazy, gagal start berarti fetch gagal (fail-closed), dan ditutup
  oleh `fetcher_cleanup`.
- Proxy hanya tunnel `CONNECT`; tidak ada inspeksi atau terminasi TLS.

## Consequences

- C-1 untuk jalur HTTP(S) `httpx` dan browser ditutup; DNS rebinding tidak dapat
  mengganti target antara pengecekan dan connect.
- Residual: kompromi renderer, kanal non-HTTP (WebRTC/QUIC dimitigasi tetapi bukan
  sandbox penuh), dan request `Upgrade`/WebSocket ditolak proxy. Proxy lokal tidak
  memakai autentikasi dan berjalan di proses API; batasi akses host.
- Test: `tests/test_egress.py`, `tests/test_guardrails.py` (pinned resolver),
  `tests/test_fetch.py` (httpx/Chrome memakai proxy).
