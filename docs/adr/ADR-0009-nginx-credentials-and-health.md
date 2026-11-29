# ADR-0009: Kredensial dan health indicator untuk Nginx

**Status:** Accepted

## Context

Sebelumnya satu `UI_API_KEY` dipakai bersama Nginx (suntik key) dan API (auth). Satu
key untuk dua peran membuat rotasi harus menyentuh dua service dan mencampur "identitas
UI" dengan "kunci yang diizinkan API". Selain itu `/healthz` Nginx selalu 200 walau API
mati, sehingga health check port publish menganggap Nginx sehat padahal UI/API tidak.

## Decision

- Credential terpisah: `UI_API_KEY` (browser → Nginx `/ui-api/*`) harus terdaftar di
  `API_ALLOWED_KEYS`; `UI_TO_API_KEY` (Nginx → API) boleh berbeda dan juga wajib terdaftar.
  Nginx menyuntik `Authorization: Bearer ${UI_TO_API_KEY}`; `UI_API_KEY` hanya divalidasi
  saat startup (harus ada di `API_ALLOWED_KEYS`); request UI memakai `UI_TO_API_KEY` yang
  disuntik Nginx dan tidak pernah dipakai di template.
- Nginx mengekspos dua health check: `/healthz` (Nginx hidup, tidak berubah) dan
  `/healthz/ready` (proxy ke API `/healthz`; 502 bila API mati). Health check port Docker
  dan staging memakai `/healthz/ready`.
- Nginx menolak start bila `UI_TO_API_KEY`/`UI_API_KEY` kosong: Compose mewajibkannya via
  `${UI_TO_API_KEY:?...}` / `${UI_API_KEY:?...}`.

## Consequences

- Rotasi key terpisah per peran; staging tidak bisa memakai `UI_API_KEY` yang sama tanpa
  sadar — key berbeda per instance.
- `.env` lama tanpa `UI_TO_API_KEY` gagal-fast di `config.py` (pesan menyebut variabelnya).

## Amendment 2026-11-28

Implementasi saat ini tidak menegakkan `UI_API_KEY` di Nginx: browser tidak
mengirimnya dan template hanya memakai `UI_TO_API_KEY`. `UI_API_KEY` hanya
divalidasi saat startup; selama tercantum di `API_ALLOWED_KEYS`, key itu masih
berlaku sebagai bearer untuk `/api/`. Rotasi `UI_API_KEY` tidak mengubah akses UI.
Keputusan untuk menegakkan atau menghapusnya dicatat di `docs/GOVERNANCE.md` §5 #3.

## Amendment 2026-11-29 (readiness)

`/healthz/ready` kini mem-proxy API `/readyz`, yang memeriksa ping Redis bila
limiter aktif. Healthcheck container API juga memakai `/readyz`; Redis memiliki
healthcheck sendiri dan API menunggu `service_healthy`. Lihat ADR-0015.

## Amendment 2026-11-29

`UI_API_KEY` kini ditegakkan oleh Nginx: browser meminta operator memasukkan kunci,
mengirim `Authorization: Bearer <UI_API_KEY>`, dan Nginx menolak 401 bila tidak
cocok. Setelah itu Nginx tetap menyuntik `UI_TO_API_KEY`. Kunci dibatasi ke
karakter `[A-Za-z0-9._~+/=-]`. Amendment 2026-11-28 yang menyatakan key tidak
ditegakkan digantikan oleh amendment ini.
