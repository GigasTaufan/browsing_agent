# Evaluasi Kuartalan & Tren Kualitas

Evaluasi offline berbayar; jangan dijalankan di setiap PR.

## 1. Prasyarat

- `.env`/environment berisi kredensial provider dan `EVAL_*` sesuai `.env.example`.
- Dependency evaluasi: `uv sync --locked --group eval`.
- Dataset tervalidasi: `uv run --no-sync python -m evals validate --dataset evals/data/synthesis_seed.jsonl`.
- Output evaluasi tidak boleh di-commit (`eval-results/` di gitignore) karena
  memuat jawaban dan data pengguna.

## 2. Run Kuartalan

1. Tentukan budget (`EVAL_MAX_LM_CALLS`, `EVAL_GEPA_METRIC_CALLS`) dan setujui
   dengan pemilik biaya.
2. Jalankan smoke lebih dulu (ganti `YEAR-QN` sesuai kuartal):
   ```bash
   uv run --no-sync python -m evals run \
     --dataset evals/data/synthesis_seed.jsonl \
     --output eval-results/YEAR-QN-smoke --smoke
   ```
3. Jika smoke sehat, jalankan run penuh dengan output kuartal:
   ```bash
   uv run --no-sync python -m evals run \
     --dataset evals/data/synthesis_seed.jsonl \
     --output eval-results/YEAR-QN
   ```
4. Ringkas tren dari semua run:
   ```bash
   uv run --no-sync python scripts/eval_trend.py --results-dir eval-results
   ```
5. Salin ringkasan (bukan output mentah) ke `docs/EVAL_TREND.md`, lalu review
   baseline vs optimized, citation valid rate, unsupported rate, dan biaya.

## 3. Interpretasi

- Seed 18 kasus sintetis hanya menguji harness dan regresi; bukan bukti kualitas
  produksi.
- Penurunan skor/citation atau kenaikan unsupported rate perlu tindakan sebelum
  rilis berikutnya.
- Run `failed`/`inconclusive` tidak boleh dianggap perbaikan kualitas.
- Jangan menghapus `eval-results/` sebelum catatan tren dan keputusan review dicatat.

## 4. Trend Log

Lihat `docs/EVAL_TREND.md`. Isi hanya metrik agregat; jangan menyalin pertanyaan,
jawaban, atau isi halaman.
