# Rilis Otomatis — Browsing Agent

Dokumen ini melengkapi `docs/RUNBOOK.md` untuk jalur rilis berbasis tag.

## 1. Prasyarat

1. Quality gate hijau dan `CHANGELOG.md` memiliki section `## [X.Y.Z] - YYYY-MM-DD`
   yang tidak kosong.
2. `version` di `pyproject.toml` sama dengan `X.Y.Z`; jalankan `uv lock` setelah bump.
3. Perubahan sudah di `main` (atau commit rilis yang disepakati).

Validasi lokal sebelum tag:

```bash
uv run --no-sync python scripts/check_release.py --tag vX.Y.Z
```

Skrip menolak tag yang tidak berformat `vX.Y.Z`, versi pyproject yang berbeda,
section CHANGELOG yang hilang/kosong, dan dapat menulis catatan rilis
(`--notes-out release-notes.md`).

## 2. Alur CI

Push tag `vX.Y.Z` memicu workflow GitHub Actions dan pipeline GitLab:

1. Quality, security, dan eval gate harus lulus.
2. Image API dibangun dari `Dockerfile`.
3. **Trivy** memindai image dengan severity `CRITICAL,HIGH`; temuan menggagalkan
   rilis (`exit-code 1`).
4. **SBOM** SPDX JSON dibuat dan diunggah sebagai artifact (retensi 90 hari).
5. Image didorong ke registry:
   - GitHub: `ghcr.io/<owner>/<repo>:X.Y.Z` dan `:latest`.
   - GitLab: `${CI_REGISTRY_IMAGE}:X.Y.Z` dan `:latest`.
6. GitHub Release / GitLab Release dibuat memakai catatan dari CHANGELOG.

Untuk registry GitLab, container registry project harus aktif dan job memakai
`CI_REGISTRY_*` bawaan. Untuk GHCR, workflow memakai `GITHUB_TOKEN` dengan
`packages: write`.

## 3. Kebijakan Kerentanan

- Rilis **diblokir** jika Trivy menemukan `CRITICAL` atau `HIGH` yang **sudah memiliki fix**
  (scan memakai `--ignore-unfixed`). Temuan tanpa fix upstream tetap dicatat di
  artifact/audit bulanan dan harus ditinjau sebagai risiko; jangan menonaktifkan
  scanner atau menambahkan exception tanpa persetujuan maintainer/security.
- Image runtime menghapus `pip`/`setuptools`/`wheel`; tool Python dijalankan dari
  `.venv` yang di-lock. Ini mengurangi permukaan paket yang tidak dipakai.
- SBOM adalah artifact rilis; simpan bersama catatan rilis minimal selama
  dukungan versi tersebut.
- Image `latest` hanya penunjuk; rollback memakai tag versi yang immutable.

## 4. Rollback

Gunakan tag versi sebelumnya:

```bash
git checkout vPREV
docker compose up -d --build
```

Validasi `/healthz/ready`, `/healthz`, dan smoke API seperti di RUNBOOK.
