# Governance, SLO, dan Klasifikasi Data — Browsing Agent

**Status:** baseline M0, 2026-11-28. Dokumen ini adalah proposal operasional dan
memerlukan persetujuan pemilik produk/operasi sebelum dijadikan komitmen.
**Ruang lingkup:** deployment Compose satu host (intranet) sesuai `README.md`,
`docs/RUNBOOK.md`, dan ADR-0006. Di luar ruang lingkup ini, nilai SLO dan retensi
harus ditinjau ulang.

---

## 1. Stakeholder

| Peran | Tanggung jawab | Status |
|---|---|---|
| Pengguna akhir | Mengajukan pertanyaan melalui UI/CLI dan memeriksa citations | Intranet |
| Caller API | Memanggil `/api/v1/ask` dengan bearer key sendiri | Terdaftar di `API_ALLOWED_KEYS` |
| Operator | Deploy, rotasi key, health monitoring, respons insiden | **Belum ditunjuk** |
| Maintainer | Kode, tes, dependency, rilis, ADR | Tim pengembang |
| Pemilik data/privasi | Menyetujui retensi trace/log dan akses MLflow | **Belum ditunjuk** |
| Security reviewer | Meninjau perubahan auth, SSRF, rate limit, secrets, container | **Belum ditunjuk** |

---

## 2. Service Level Objectives (proposal)

Target berikut adalah baseline yang harus disetujui. Konfigurasi saat ini memakai
deadline request 120 detik dan Nginx 190 detik; satu panggilan LLM pada agent
path dibatasi 60 detik tanpa retry SDK. Target p99 120 detik belum terpenuhi
karena overrun satu panggilan LLM; lihat catatan deadline di bawah.

| SLO | Target proposal | Cara ukur | Catatan |
|---|---|---|---|
| Availability | 99,5% per 30 hari | `/healthz/ready` dan log `api.request` | Error budget ≈3 jam 36 menit/bulan |
| Latency p95 | ≤90 detik | `duration_ms` pada `api.request` | Hanya request sukses (2xx) |
| Latency p99 | ≤120 detik | `duration_ms` pada `api.request` | Hanya request sukses (2xx) |
| Error rate 5xx | ≤2% | `outcome="error"` / total request | Tidak termasuk 429/503 terkontrol |
| Readiness | ≤2 detik | `/healthz/ready` | Saat ini hanya memeriksa API |
| Rate limit | 10 request/menit/key | Redis `INCR` bucket | Shared key UI = shared bucket |
| Concurrency | 4 run agent aktif | `MAX_CONCURRENT_AGENT_RUNS` | Kelebihan → 429 `server_busy` |
| Tracing | Non-blocking | Startup/request | MLflow tidak terjangkau tidak menggagalkan request |

**Kebijakan error budget (proposal):** jika 50% error budget terpakai dalam satu
periode, rilis non-esensial ditahan sampai penyebabnya diketahui; jika habis,
hanya perbaikan reliability/security yang dirilis sampai review selesai.

**Deadline request:** `AGENT_REQUEST_TIMEOUT=120` detik dan Nginx 190 detik
(ADR-0014). Satu panggilan LLM yang sudah berjalan dapat overrun hingga
`LLM_TIMEOUT=60`, sehingga target p99 120 detik belum terpenuhi (efektif sekitar
180 detik) sampai ada pembatalan LLM atau model async job.

---

## 3. Klasifikasi Data

| Kelas | Contoh | Lokasi | Retensi proposal | Akses |
|---|---|---|---|---|
| **Public** | README, PRD, ADR, UI statis, dokumentasi | Repo, Nginx | Selama repo | Siapa pun dengan akses repo/UI |
| **Internal** | `/metrics`, `api.request` (outcome/status/durasi), konfigurasi Compose non-secret | Log container, memori API | Log 30 hari | Operator |
| **Confidential** | Pertanyaan pengguna, jawaban akhir, citations, isi halaman yang di-fetch, trace MLflow | MLflow, stdout log, memori request | 30 hari untuk trace/log | Operator dan pembaca MLflow yang disetujui |
| **Secret** | `API_ALLOWED_KEYS`, `UI_API_KEY`, `UI_TO_API_KEY`, kredensial ModelHub/Azure, `SEARXNG_SECRET`, URL Redis dengan kredensial, isi `.env` | `.env`, environment container | Sampai rotasi | Operator/secret manager; tidak boleh masuk log, trace, atau repo |

Catatan:

- `fetch` menyimpan teks halaman ke `EvidenceStore` hanya selama satu request.
- MLflow mencatat pertanyaan dan jawaban mentah serta prompt yang memuat isi halaman;
  perlakukan experiment sebagai data **Confidential**.
- `oplog` tidak mencatat pertanyaan, jawaban, atau key; `print` pada `tools/search.py`
  dan `tools/fetch.py` masih dapat memuat query/URL dan harus dianggap **Internal**.

---

## 4. Retensi dan Pemulihan

| Data | Retensi saat ini | Target proposal | Pemulihan |
|---|---|---|---|
| Evidence per request | Selama request | Tidak dipersistenkan | Tidak berlaku |
| Bucket rate limit Redis | `RATE_LIMIT_WINDOW_SECONDS × RATE_LIMIT_BUCKET_TTL_FACTOR` (default 120 detik) | Sama | Reset wajar saat Redis restart; kuota sementara hilang |
| Log container | Tidak dibatasi | 30 hari dengan rotasi | Bergantung platform |
| Trace MLflow | Diatur server MLflow (di luar repo) | 30 hari, akses terbatas, TLS | **Tidak diketahui**; perlu konfirmasi operator MLflow |
| Backup | Tidak ada untuk Redis | Tidak diperlukan (ephemeral) | — |

---

## 5. Keputusan Terbuka

| # | Keputusan | Pemilik | Target |
|---|---|---|---|
| 1 | Penunjukan operator, pemilik data, dan security reviewer | Pemilik produk | Sebelum M1 |
| 2 | Terminasi TLS dan batas jaringan ingress | Operator | M1 |
| 3 | Apakah `UI_API_KEY` ditegakkan atau dihapus | Pemilik produk + security | Selesai: ditegakkan Nginx (ADR-0013) |
| 4 | Apakah container API boleh mencapai cloud metadata/host gateway | Security | Dimitigasi ADR-0012 untuk HTTP(S) fetch/browser; proses lain di container tetap |
| 5 | Persetujuan target SLO dan retensi 30 hari | Pemilik produk/privasi | M2 |
| 6 | Kebijakan akses dan retensi MLflow | Operator MLflow | M2 |

---

## 6. Tinjauan

- Tinjauan kuartalan terhadap SLO, error budget, retensi, dan akses.
- Tinjauan segera setelah insiden keamanan, kebocoran data, atau perubahan
  arsitektur yang memengaruhi auth, egress, atau penyimpanan trace.
- Setiap perubahan target harus dicatat di dokumen ini dan ADR terkait.
