# ADR-0011: Validasi setiap hop redirect dan URL final browser

**Status:** Accepted

## Context

ADR-0008 memvalidasi URL awal sebelum fetch. Namun `httpx`, Selenium, dan
`urllib` masih mengikuti redirect 3xx tanpa memeriksa target. Audit 2026-11-28
(C-1) menunjukkan redirect ke IP privat, metadata cloud, atau service internal
dapat melewati guardrail.

## Decision

- **HTTP:** `follow_redirects=False`; redirect diikuti manual maksimum
  `FETCH_MAX_REDIRECTS`. Setiap `Location` di-`urljoin` dan divalidasi
  `is_url_blocked` sebelum request berikutnya.
- **robots.txt:** `HTTPRedirectHandler` kustom memvalidasi setiap target dengan
  guardrail yang sama; batas hop memakai `FETCH_MAX_REDIRECTS`.
- **Selenium:** hanya membuka URL final hasil fetch HTTP yang sudah tervalidasi.
  URL dicek lagi sebelum navigasi dan `driver.current_url` dicek sebelum evidence
  disimpan. Host internal (`api`, `redis`, `searxng`, `nginx`, `localhost`,
  `host.docker.internal`) diblokir lewat `--host-resolver-rules`; ini mitigasi
  best-effort sampai isolasi egress penuh di T1.6.
- **Secret startup:** nilai placeholder ditolak untuk semua secret; secret yang
  diterbitkan aplikasi juga ditolak jika <32 karakter atau <8 karakter unik.
  Kredensial provider (`MODELHUB_API_KEY`, `AZURE_OPENAI_API_KEY`) tidak tunduk
  pada batas panjang karena formatnya ditentukan provider. `config.py` menolak
  tanpa mencetak nilainya.

## Consequences

- Redirect HTTP/robots ke alamat privat atau metadata ditolak sebelum request.
- Navigasi JavaScript/meta-refresh browser ke IP privat literal masih dapat
  membuat request; kontennya tidak disimpan dan evidence tidak bertambah.
  Isolasi penuh browser/DNS pinning adalah T1.6 (slice B).
- `FETCH_MAX_REDIRECTS` menjadi variabel wajib. Secret lama yang pendek harus
  dirotasi.
- Test regresi: `tests/test_fetch.py`, `tests/test_robots.py`,
  `tests/test_config.py`.

## Amendment 2026-11-28 (slice B)

Slice B (ADR-0012) menutup residual HTTP(S) browser/HttpFetcher dengan egress proxy
lokal dan DNS pinning. Validasi redirect pada ADR ini tetap berlaku sebagai
lapisan kedua; pernyataan residual di Consequences berlaku untuk kanal non-HTTP
atau kompromi renderer.
