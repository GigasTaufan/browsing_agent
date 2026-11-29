# ADR-0014: Deadline request agent dan timeout browser

**Status:** Accepted

## Context

Request agent menjalankan beberapa panggilan LLM, retry fetch, dan fallback
Selenium. Tanpa deadline total, Nginx default 60 detik dapat mengembalikan 504
saat worker masih berjalan, dan `driver.get` tidak memiliki batas page load.
Audit 2026-11-28 mencatat REL-01 dan REL-03.

## Decision

- `AGENT_REQUEST_TIMEOUT=120`: `AgentRunState` membawa deadline kooperatif;
  research, browse, dan batas sebelum sintesis memeriksa sisa waktu.
- `HttpFetcher` memakai `min(REQUEST_TIMEOUT, sisa_waktu)` per request dan
  memotong backoff ke sisa waktu.
- API menangkap `AgentTimeoutError` dan membalas **504** `request_timeout`;
  metrik `outcome="timeout"`. CLI menampilkan pesan timeout tanpa traceback.
- Nginx `/api/` dan `/ui-api/` memakai `proxy_read_timeout`/`proxy_send_timeout`
  **190 detik** (120 deadline + satu LLM call 60 detik + margin).
- Agent API/CLI membuat LLM dengan `max_retries=0`; `LLM_MAX_RETRIES` hanya
  berlaku untuk pemanggil non-agent (mis. evaluasi). Satu panggilan LLM
  maksimum `LLM_TIMEOUT` (60 detik), termasuk bila provider mengirim 5xx.
- `BROWSER_PAGE_LOAD_TIMEOUT=30`: `set_page_load_timeout` dan `set_script_timeout`
  dipasang pada browser; per request nilainya di-clamp ke sisa deadline, begitu
  juga `WebDriverWait`.
- Tidak memakai `asyncio.wait_for`; pembatalan await tidak menghentikan thread
  agent dan dapat melanggar batas konkurensi.

## Consequences

- Request yang melewati deadline berhenti secara kooperatif dan tidak menahan
  semaphore setelah worker selesai.
- Satu panggilan LLM yang sudah berjalan tidak dapat diinterupsi; overrun
  maksimum `LLM_TIMEOUT` (60 detik). Sintesis yang selesai setelah deadline
  dikonversi menjadi 504. Target p99 120 detik di GOVERNANCE belum terpenuhi
  (efektif sekitar 180 detik) sampai ada pembatalan/async job.
- Jika Nginx mencapai 190 detik lebih dulu, body 504 berasal dari Nginx dan
  berbeda dari envelope API `request_timeout`.
- Guardrail DNS memakai resolver sistem tanpa watchdog; panggilan pustaka DDGS
  dan body yang dikirim perlahan juga tidak dapat diinterupsi. Robots dan
  search di-clamp sejauh API-nya memungkinkan.
- `.env` wajib menambahkan dua variabel baru. Nginx 190 detik harus diselaraskan
  bila nilai deadline/LLM berubah.
- Test: `tests/test_limits.py`, `tests/test_research.py`, `tests/test_api.py`,
  `tests/test_fetch.py`, `tests/integration/test_nginx_config.py`.
