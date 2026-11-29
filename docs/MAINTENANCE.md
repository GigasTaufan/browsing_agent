# Maintenance & Dependency Cadence

Dokumen ini menetapkan ritme perawatan ringan untuk deployment intranet.

## 1. Otomasi Dependency

- GitHub: `.github/dependabot.yml` membuka PR mingguan untuk `uv`, GitHub Actions,
  dan image Docker.
- GitLab: `renovate.json` menjadi konfigurasi Renovate (aktifkan Renovate app pada
  project). Minor/patch dikelompokkan agar tidak membanjiri review.
- `uv` di `Dockerfile` dipin (`uv==...`); perbarui pin bersama PR dependency.

## 2. Audit Bulanan

Lakukan pada awal bulan (estimasi 30–60 menit):

1. Review PR Dependabot/Renovate; tunggu quality, security, dan eval gate hijau.
2. Perbarui lock secara terkontrol:
   ```bash
   uv lock --upgrade
   uv sync --locked
   uv run --no-sync ruff check . && uv run --no-sync ruff format --check .
   uv run --no-sync mypy .
   uv run --no-sync python -m pytest tests/ -q --cov --cov-fail-under=84
   uv run --no-sync pip-audit
   ```
3. Build image dan jalankan Trivy `CRITICAL,HIGH` seperti workflow rilis; catat
   temuan yang tidak dapat diperbaiki.
4. Jika ada update runtime/base image, jalankan smoke Docker dan `/healthz/ready`.
5. Catat tanggal, PR, hasil audit, dan exception risiko di tiket internal.

Jangan menonaktifkan gate keamanan untuk mempercepat merge; gunakan issue risiko
tertulis dan persetujuan maintainer/security.

## 3. Ritme Lain

| Frekuensi | Aktivitas | Pemilik |
|---|---|---|
| Mingguan | Review PR dependency otomatis | Maintainer |
| Bulanan | Audit dependency + Trivy + smoke image | Maintainer/operator |
| Kuartalan | Evaluasi offline + review tren kualitas (`docs/EVALUATION.md`) | Maintainer + pemilik produk |
| Setiap rilis | `docs/RELEASE.md` dan RUNBOOK | Maintainer |

Rotasi kredensial mengikuti kebijakan operator; jangan menaruh nilai secret di
tiket, log, atau dokumen ini.
