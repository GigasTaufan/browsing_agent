# Baseline Kapasitas & Beban

Baseline ini adalah pagar konfigurasi, bukan janji throughput.

## 1. Batas yang Berlaku

| Batas | Nilai referensi | Efek |
|---|---|---|
| Agent konkuren | `MAX_CONCURRENT_AGENT_RUNS=4` | Request ke-5 saat semua sibuk → 429 `server_busy` |
| Deadline request | `AGENT_REQUEST_TIMEOUT=120` | 504 `request_timeout`; Nginx menunggu 190s |
| HTTP client | Per thread worker | Fetch paralel antar thread; browser tetap satu lock global |
| URL per query | `MAX_URLS_PER_QUERY` | Batas fetch per run |
| Tool call | `MAX_TOOL_CALLS` | Batas search/fetch per run |
| Request body | `MAX_REQUEST_BYTES=16384` | 413 sebelum parse |

Bottleneck yang diharapkan: panggilan LLM, lalu browser fallback Chrome (satu
sesi/lock), lalu bandwidth/provider pencarian. Redis hanya untuk rate limit.

## 2. Load Smoke

Jalankan setelah API siap dan dengan budget LLM yang disetujui:

```bash
uv run --no-sync python scripts/load_smoke.py \
  --url http://localhost:8080/api/v1/ask \
  --api-key "$API_KEY" \
  --requests 8 --concurrency 4
```

Script mencetak status count, median, p95, dan max latency. Exit nonzero jika ada
5xx/network error. Simpan hasil di tiket kapasitas, bukan di repo.

## 3. Template Hasil

| Tanggal | Model | Concurrency | Requests | Status | p50 | p95 | Max | Catatan |
|---|---|---:|---:|---|---:|---:|---:|---|
| — | — | — | — | — | — | — | — | Belum diukur pada deployment nyata. |

Naikkan `MAX_CONCURRENT_AGENT_RUNS` hanya setelah pengukuran menunjukkan memori
container, kuota provider, dan Nginx masih aman. Jangan menaikkan batas hanya
untuk menghilangkan 429.
