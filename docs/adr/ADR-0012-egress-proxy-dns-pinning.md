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
- `HttpFetcher` (klien httpx untuk fetch) memakai proxy dengan `trust_env=False`;
  Chrome memakai `--proxy-server`, `--proxy-bypass-list=<-loopback>`, dan
  `--disable-quic`.
- Semua request/subresource/redirect browser lewat proxy; target privat/metadata
  ditolak sebelum koneksi.
- Proxy dimulai lazy, gagal start berarti fetch gagal (fail-closed), dan ditutup
  oleh `fetcher_cleanup`.
- HTTPS memakai `CONNECT` sebagai opaque tunnel; HTTP absolute-form diteruskan
  tanpa terminasi TLS dan tanpa inspeksi konten. `Upgrade`/WebSocket plaintext
  ditolak 501; `wss://` lewat `CONNECT` dan di-tunnel.

## Consequences

- C-1 untuk jalur HTTP(S) `HttpFetcher` dan browser ditutup; DNS rebinding tidak
  dapat mengganti target antara pengecekan dan connect.
- Residual: kompromi renderer, kanal non-HTTP (WebRTC/QUIC dimitigasi tetapi bukan
  sandbox penuh), proxy lokal tanpa autentikasi di `127.0.0.1`, HTTP plaintext
  diteruskan tanpa inspeksi, dan request `Upgrade`/WebSocket plaintext ditolak.
  `wss://` lewat `CONNECT` dan di-tunnel.
- Test: `tests/test_egress.py`, `tests/test_guardrails.py` (pinned resolver),
  `tests/test_fetch.py` (HttpFetcher/Chrome memakai proxy).
