# ADR-0017: Run context netral, fetch paralel, dan registry provider

**Status:** Accepted

## Context

`tools` mengimpor `agent.planner` untuk state per-run, `storage` mengimpor
`tools.extract`, satu `HttpFetcher` global dilindungi lock di sekitar network I/O,
cache robots tidak dibatasi, dan provider pencarian di-hardcode di `search_web`.
Ini menyulitkan reuse, membatasi concurrency fetch menjadi satu, dan membuat
penambahan provider serta validasi konfigurasi tidak konsisten.

## Decision

- `run_context.py` menjadi modul netral untuk `AgentRunState`, exception, limit,
  blocked domain, dan `AgentRunResult`. `tools` dan `policy` mengimpor modul ini,
  bukan `agent`. `models.py` menyimpan `ExtractedPage`; `storage` memakai model
  bersama tanpa mengimpor `tools`.
- `HttpFetcher` disimpan per thread (`threading.local`), bukan singleton global.
  Tidak ada lock di sekitar `fetch`; semua klien didaftarkan dan ditutup saat
  `fetcher_cleanup`.
- Cache robots memakai `OrderedDict` LRU dengan batas `ROBOTS_CACHE_MAX_ENTRIES`,
  dilindungi lock. Fetch jaringan dilakukan di luar lock; thread lain yang
  mengisi domain yang sama selama fetch akan memakai hasil yang lebih baru.
- `tools/search.py` menyediakan `register_search_provider` dan
  `validate_search_provider`; provider bawaan didaftarkan di modul yang sama.
  Config tidak lagi memakai whitelist nama provider hardcoded. API memanggil
  `validate_search_provider()` saat startup; CLI memvalidasi saat pencarian.
- `SEARXNG_BASE_URL` divalidasi saat startup jika `SEARCH_PROVIDER=searxng`.

## Consequences

- Layer `tools` tidak lagi bergantung pada `agent`; `storage` tidak bergantung
  pada `tools`. Test `tests/test_layering.py` menjaga kontrak ini.
- Fetch konkuren tidak diserialisasi oleh satu lock; jumlah klien mengikuti
  jumlah thread worker. Browser Selenium tetap memakai satu sesi global dan
  lock browser, karena driver Chrome tidak aman dipakai bersamaan.
- Cache robots dibatasi dan aman terhadap akses bersamaan; domain yang jarang
  dipakai akan dievakuasi lebih dulu.
- Provider baru cukup didaftarkan; nama provider dipilih lewat `.env` dan
  divalidasi saat startup API. Provider kustom yang tidak terdaftar gagal
  cepat, bukan mengembalikan hasil kosong.
- Test: `tests/test_layering.py`, `tests/test_limits.py`, `tests/test_fetch.py`,
  `tests/test_robots.py`, `tests/test_search_provider.py`, `tests/test_api.py`.
