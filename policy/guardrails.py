"""
Guardrails keamanan: menolak query atau URL berbahaya.

Query: hanya upaya otomasi/login bypass, paywall bypass, dan personal data harvesting
yang diblokir (sesuai PRD) — kata tunggal seperti "password" pada pertanyaan sah lolos.
URL: domain per-label, path login, serta URL internal/privat (SSRF) ditolak.
"""

import ipaddress
import re
import socket
from urllib.parse import urlparse

import config


class BlockedTarget(ValueError):
    """URL target fetch ditolak guardrail."""


# Pola upaya bypass / otomasi ilegal (word boundary, case-insensitive).
_BLOCKED_PATTERNS = re.compile(
    r"\b(?:"
    r"automate login|login automation|auto-?login"
    r"|bypass|paywall|credential stuffing|brute force|harvest|personal data|scrape private"
    r")\b",
    re.IGNORECASE,
)


def is_query_blocked(query: str) -> tuple[bool, str]:
    """
    Cek apakah query pengguna mengandung upaya yang dilarang.

    Returns:
        (True, reason) jika query diblokir.
        (False, "") jika lolos.
    """
    match = _BLOCKED_PATTERNS.search(query)
    if match:
        return True, (
            f"[Guardrail]: Query mengandung kata kunci yang tidak diizinkan ('{match.group()}'). "
            "Agen ini tidak melakukan login automation, bypass, atau scraping data pribadi."
        )
    return False, ""


def _is_private_ip(value: str | int) -> bool:
    """True jika alamat IP tidak publik (privat, loopback, link-local, reserved)."""
    ip = ipaddress.ip_address(value)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not ip.is_global


def _resolve_answers(hostname: str, port: int) -> list[tuple]:
    """Kumpulkan jawaban A/AAAA; family tanpa record tidak menggagalkan pengecekan."""
    answers: list[tuple] = []
    for family in (socket.AF_INET, socket.AF_INET6):
        try:
            answers.extend(
                socket.getaddrinfo(hostname, port, family=family, proto=socket.IPPROTO_TCP)
            )
        except OSError, UnicodeError:
            # Host A-only/AAAA-only atau nama tidak dapat di-encode: family ini gagal.
            continue
    return answers


def _resolves_to_private(hostname: str, port: int) -> bool:
    """True jika hostname menuju alamat privat; family tanpa record tidak menggagalkan pengecekan."""
    answers = _resolve_answers(hostname, port)
    if not answers:
        return True  # Tidak ada alamat yang bisa diverifikasi -> fail-closed
    return any(_is_private_ip(sockaddr[0]) for *_, sockaddr in answers)


def _check_url_policy(url: str) -> tuple[str, int]:
    """Validasi skema/domain/path/host dan kembalikan hostname serta port."""
    try:
        parsed = urlparse(url)
    except ValueError:
        raise BlockedTarget("[Guardrail]: URL tidak valid.") from None
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise BlockedTarget("[Guardrail]: Hanya URL http/https yang diizinkan.")

    hostname = (parsed.hostname or "").lower()
    domain = parsed.netloc.lower()
    if not hostname:
        raise BlockedTarget("[Guardrail]: URL tidak memiliki hostname.")

    for blocked in config.GUARDRAIL_BLOCKED_DOMAINS:
        if hostname == blocked or hostname.endswith("." + blocked):
            raise BlockedTarget(
                f"[Guardrail]: Domain '{domain}' termasuk dalam daftar yang tidak diizinkan."
            )

    # Tolak URL yang mengandung path login
    path_lower = parsed.path.lower()
    if any(f"/{kw}" in path_lower for kw in config.GUARDRAIL_BLOCKED_PATH_SEGMENTS):
        raise BlockedTarget(
            "[Guardrail]: URL mengandung halaman login/autentikasi — tidak diizinkan."
        )

    try:
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError:
        raise BlockedTarget("[Guardrail]: Port pada URL tidak valid.") from None

    # Hostname tanpa titik hanya dipakai service internal container (redis, api, searxng).
    if hostname == "localhost" or hostname.endswith(".localhost") or "." not in hostname:
        raise BlockedTarget("[Guardrail]: URL menuju host internal — tidak diizinkan.")

    return hostname, port


def resolve_pinned_ip(hostname: str, port: int) -> str:
    """Resolve sekali dan kembalikan IP publik untuk koneksi yang di-pin."""
    answers = _resolve_answers(hostname, port)
    if not answers or any(_is_private_ip(sockaddr[0]) for *_, sockaddr in answers):
        raise BlockedTarget("[Guardrail]: URL menuju alamat internal/privat — tidak diizinkan.")
    return str(answers[0][-1][0])


def resolve_url_target(url: str) -> tuple[str, int, str]:
    """Validasi URL dan kembalikan (hostname, port, IP publik yang di-pin)."""
    hostname, port = _check_url_policy(url)
    return hostname, port, resolve_pinned_ip(hostname, port)


def is_url_blocked(url: str) -> tuple[bool, str]:
    """
    Cek apakah URL menuju domain sensitif atau alamat internal/privat.

    Returns:
        (True, reason) jika URL diblokir.
        (False, "") jika lolos.
    """
    try:
        hostname, port = _check_url_policy(url)
    except BlockedTarget as exc:
        return True, str(exc)

    if _resolves_to_private(hostname, port):
        return True, "[Guardrail]: URL menuju alamat internal/privat — tidak diizinkan."

    return False, ""
