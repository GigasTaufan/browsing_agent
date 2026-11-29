"""
Pengecekan kebijakan robots.txt menggunakan urllib.robotparser.
Meng-cache robots.txt per domain untuk mencegah fetch ulang.
"""

import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import config
from policy.guardrails import is_url_blocked
from policy.rate_limit import DomainRateLimiter
from run_context import AgentTimeoutError

# Cache robots.txt per domain dengan LRU terbatas; timestamp dipisah agar TTL
# tetap sederhana. Semua akses cache dilindungi lock; network fetch di luar lock.
_robots_cache: OrderedDict[str, RobotFileParser] = OrderedDict()
_cache_timestamp: dict[str, float] = {}
_robots_lock = threading.Lock()


def _get_robots_url(target_url: str) -> str:
    """Bangun URL robots.txt dari URL target."""
    parsed = urlparse(target_url)
    base = f"{parsed.scheme}://{parsed.netloc}"
    return urljoin(base, "/robots.txt")


def _open_robots(
    request: urllib.request.Request,
    timeout: float | None = None,
    deadline: float | None = None,
):
    """Buka robots.txt dengan redirect handler yang memvalidasi setiap target."""
    request_timeout = (
        config.REQUEST_TIMEOUT
        if timeout is None
        else min(config.REQUEST_TIMEOUT, max(0.0, timeout))
    )
    if request_timeout <= 0:
        raise AgentTimeoutError("Batas waktu request telah tercapai.")
    opener = urllib.request.build_opener(_SafeRedirectHandler(deadline))
    return opener.open(request, timeout=request_timeout)


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Tolak redirect robots.txt menuju URL yang diblokir guardrail."""

    def __init__(self, deadline: float | None = None):
        super().__init__()
        self.max_redirections = config.FETCH_MAX_REDIRECTS  # type: ignore[misc]
        self.deadline = deadline

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise AgentTimeoutError("Batas waktu request telah tercapai.")
        target = urljoin(req.full_url, newurl)
        blocked, reason = is_url_blocked(target)
        if blocked:
            raise urllib.error.HTTPError(
                target,
                code,
                f"Redirect ditolak: {reason}",
                headers,
                fp,
            )
        return super().redirect_request(req, fp, code, msg, headers, target)


def _fetch_robots_txt(robots_url: str, timeout: float | None = None) -> RobotFileParser:
    """
    Ambil dan parse robots.txt dari URL.
    Gunakan timeout dan user-agent yang transparan.
    """
    rp = RobotFileParser()
    rp.set_url(robots_url)
    deadline = None if timeout is None else time.monotonic() + timeout
    request_timeout = (
        config.REQUEST_TIMEOUT
        if timeout is None
        else min(config.REQUEST_TIMEOUT, max(0.0, timeout))
    )
    if request_timeout <= 0:
        raise AgentTimeoutError("Batas waktu request telah tercapai.")

    try:
        req = urllib.request.Request(
            robots_url,
            headers={"User-Agent": config.USER_AGENT},
            method="GET",
        )
        with _open_robots(req, timeout=request_timeout, deadline=deadline) as response:
            # Parse langsung dari bytes response
            rp.parse(response.read().decode("utf-8", errors="replace").splitlines())
        if deadline is not None and time.monotonic() >= deadline:
            raise AgentTimeoutError("Batas waktu request telah tercapai.")
    except AgentTimeoutError:
        raise
    except Exception as e:
        # 404 = robots.txt tidak ada -> RFC 9309: semua diizinkan.
        # Error lain (timeout, 5xx, DNS): ikut kebijakan ROBOTS_FAIL_OPEN.
        is_404 = isinstance(e, urllib.error.HTTPError) and e.code == 404
        allow = is_404 or config.ROBOTS_FAIL_OPEN
        verdict = "Diizinkan" if allow else "Ditolak"
        print(f"[Robots Policy]: Gagal mengambil {robots_url} ({e}). {verdict}.")
        if allow:
            rp.allow_all = True  # type: ignore[attr-defined]  # atribut runtime stdlib
        else:
            rp.disallow_all = True  # type: ignore[attr-defined]  # atribut runtime stdlib

    return rp


def get_robots_parser(
    target_url: str,
    timeout: float | None = None,
    rate_limiter: DomainRateLimiter | None = None,
) -> RobotFileParser:
    """
    Mengembalikan RobotFileParser untuk domain dari URL target.
    Menggunakan cache dengan TTL 1 jam.
    """
    parsed = urlparse(target_url)
    domain = parsed.netloc.lower()
    now = time.time()

    with _robots_lock:
        cached = _robots_cache.get(domain)
        if (
            cached is not None
            and now - _cache_timestamp.get(domain, 0) <= config.ROBOTS_CACHE_TTL_SECONDS
        ):
            _robots_cache.move_to_end(domain)
            return cached

    robots_url = _get_robots_url(target_url)
    if rate_limiter is not None:
        rate_limiter.wait_if_needed(robots_url)
    parser = _fetch_robots_txt(robots_url, timeout=timeout)
    fetched_at = time.time()

    with _robots_lock:
        # Thread lain mungkin sudah mengisi domain ini selama fetch.
        cached = _robots_cache.get(domain)
        if (
            cached is not None
            and fetched_at - _cache_timestamp.get(domain, 0) <= config.ROBOTS_CACHE_TTL_SECONDS
        ):
            _robots_cache.move_to_end(domain)
            return cached

        _robots_cache[domain] = parser
        _robots_cache.move_to_end(domain)
        _cache_timestamp[domain] = fetched_at
        while len(_robots_cache) > config.ROBOTS_CACHE_MAX_ENTRIES:
            oldest, _ = _robots_cache.popitem(last=False)
            _cache_timestamp.pop(oldest, None)
        return parser


def is_url_allowed(
    target_url: str,
    user_agent: str | None = None,
    timeout: float | None = None,
    rate_limiter: DomainRateLimiter | None = None,
) -> bool:
    """
    Cek apakah URL diizinkan oleh robots.txt domain-nya.
    Meng-handle edge case: jika robots.txt tidak bisa di-fetch, asumsikan diizinkan.
    """
    if not target_url.startswith(("http://", "https://")):
        return False  # URL tidak valid — tolak

    ua = user_agent or config.USER_AGENT
    rp = get_robots_parser(target_url, timeout=timeout, rate_limiter=rate_limiter)

    # Jika cache menggunakan fallback allow_all, langsung return True
    if getattr(rp, "allow_all", False):
        return True

    try:
        return rp.can_fetch(ua, target_url)
    except AgentTimeoutError:
        raise
    except Exception as e:
        print(f"[Robots Policy]: Error parsing robots.txt untuk {target_url}: {e}")
        return config.ROBOTS_FAIL_OPEN  # Fail-open default: izinkan jika parser error
