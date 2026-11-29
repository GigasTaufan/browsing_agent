# ADR-0016: Limiter inbound wajib dan batas ukuran request/response

**Status:** Accepted

## Context

Rate limiter inbound sebelumnya opsional: `RATE_LIMIT_REDIS_URL` kosong membuat
API berjalan tanpa kuota per caller. Request API juga belum dibatasi sebelum
body di-parse, dan egress proxy meneruskan respons upstream tanpa batas byte.
Keduanya dapat dipakai untuk menghabiskan memori/kuota (OPS-06, REL-04/05).

## Decision

- API **wajib** memiliki inbound rate limiter. Tanpa `rate_limiter` eksplisit,
  `RATE_LIMIT_REDIS_URL` harus terisi; jika tidak, lifespan gagal start dengan
  `RuntimeError`. CLI tidak terpengaruh karena tidak membuat API app.
- `MAX_REQUEST_BYTES` (default 16384) membatasi `Content-Length` request API
  melalui middleware sebelum body di-parse; pelanggaran → 413
  `request_too_large` + `X-Request-ID`. Nginx menolak body >16k di edge dengan
  `client_max_body_size 16k`; nilai keduanya harus selaras.
- `FETCH_MAX_RESPONSE_BYTES` (default 2000000) membatasi transfer di egress
  proxy: respons HTTP dihentikan setelah batas, dan tunnel CONNECT dihentikan
  per arah setelah batas. Batas mencakup header; koneksi ditutup saat terpotong.
- Batas response adalah pagar keselamatan, bukan jaminan konten lengkap:
  dokumen lebih besar dipotong dan dapat ditolak extractor.

## Consequences

- Deployment API tanpa Redis gagal startup (fail-closed), bukan melayani tanpa
  kuota. Compose sudah mewajibkan `RATE_LIMIT_REDIS_URL`.
- `MAX_REQUEST_BYTES` dan `FETCH_MAX_RESPONSE_BYTES` menjadi variabel wajib;
  `.env` lama harus diperbarui dari `.env.example`.
- Download/aset HTTPS yang melewati batas tunnel akan terputus; operator dapat
  menaikkan batas dengan mempertimbangkan memori container.
- Test: `tests/test_api.py`, `tests/test_config.py`, `tests/test_egress.py`,
  `tests/integration/test_nginx_config.py`.
