"""
Tool pencarian web dengan provider pluggable (DuckDuckGo / SearXNG),
ranking dan deduplikasi hasil. Counter state per query (bukan global).
"""

import time
from collections.abc import Callable

import httpx
from ddgs import DDGS
from pydantic import BaseModel

import config
from run_context import AgentTimeoutError, check_and_increment, get_run_state


class SearchResult(BaseModel):
    """Satu hasil pencarian: judul, URL, dan cuplikan teks."""

    title: str
    url: str
    snippet: str


SearchProvider = Callable[[str, float | None], list[SearchResult]]
_search_providers: dict[str, SearchProvider] = {}


def register_search_provider(name: str, provider: SearchProvider) -> None:
    """Daftarkan provider pencarian; search_web tidak perlu diubah untuk provider baru."""
    _search_providers[name] = provider


def validate_search_provider(name: str | None = None) -> str:
    """Pastikan provider terdaftar; dipakai search_web dan startup API."""
    provider_name = name or config.SEARCH_PROVIDER
    if provider_name not in _search_providers:
        available = ", ".join(sorted(_search_providers))
        raise RuntimeError(
            f"[Search Tool]: SEARCH_PROVIDER tidak dikenal: {provider_name!r} "
            f"(pilihan: {available})."
        )
    return provider_name


def _score_url(url: str) -> int:
    """
    Skor kualitas URL (higher = lebih baik).
    Prefer domain kredibel sesuai SEARCH_TRUSTED_DOMAINS.
    """
    domain = url.lower()
    for trusted in config.SEARCH_TRUSTED_DOMAINS:
        if trusted in domain:
            return config.SEARCH_TRUSTED_SCORE
    return config.SEARCH_DEFAULT_SCORE


def _rank_and_dedup(results: list[SearchResult], max_results: int) -> list[SearchResult]:
    """Deduplikasi berdasarkan URL (lowercase, tanpa trailing slash) lalu rank domain kualitas."""
    seen: set[str] = set()
    unique: list[SearchResult] = []
    for result in results:
        canonical = result.url.rstrip("/").lower()
        if canonical not in seen:
            seen.add(canonical)
            unique.append(result)

    ranked = sorted(unique, key=lambda result: _score_url(result.url), reverse=True)
    return ranked[:max_results]


def _search_ddgs(query: str, timeout: float | None = None) -> list[SearchResult]:
    """Pencarian via DuckDuckGo (ddgs). Retry ladder dari DDG_RETRY_BACKENDS."""
    backends = config.DDG_RETRY_BACKENDS
    last_error: Exception | None = None
    deadline = None if timeout is None else time.monotonic() + timeout

    for attempt, backend in enumerate(backends, start=1):
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AgentTimeoutError("Batas waktu request telah tercapai.")
        try:
            ddgs_backend = "duckduckgo" if backend == "lite" else backend
            with DDGS() as ddgs:
                results = ddgs.text(
                    query,
                    backend=ddgs_backend,
                    max_results=config.SEARCH_CANDIDATE_LIMIT,
                )

            if deadline is not None and time.monotonic() >= deadline:
                raise AgentTimeoutError("Batas waktu request telah tercapai.")
            if results:
                return [
                    SearchResult(title=result["title"], url=result["href"], snippet=result["body"])
                    for result in results
                ]

            # Hasil kosong — coba backend berikutnya
            print(f"[Search Tool]: Backend '{backend}' return kosong, coba fallback...")

        except AgentTimeoutError:
            raise
        except Exception as e:
            last_error = e
            print(
                f"[Search Tool]: Gagal dengan backend '{backend}' "
                f"(attempt {attempt}/{len(backends)}): {e}"
            )
            if attempt < len(backends):
                if deadline is None:
                    wait = attempt * config.DDG_RETRY_DELAY_SECONDS
                else:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise AgentTimeoutError("Batas waktu request telah tercapai.") from e
                    wait = min(attempt * config.DDG_RETRY_DELAY_SECONDS, remaining)
                time.sleep(wait)
            continue

    raise RuntimeError(f"DuckDuckGo gagal setelah {len(backends)} attempts. Error: {last_error}")


def _search_searxng(query: str, timeout: float | None = None) -> list[SearchResult]:
    """Pencarian via SearXNG JSON API (self-hosted, tanpa API key)."""
    if not config.SEARXNG_BASE_URL:
        raise RuntimeError("SEARXNG_BASE_URL belum dikonfigurasi.")

    request_timeout = (
        config.REQUEST_TIMEOUT
        if timeout is None
        else min(config.REQUEST_TIMEOUT, max(0.0, timeout))
    )
    if request_timeout <= 0:
        raise AgentTimeoutError("Batas waktu request telah tercapai.")

    url = f"{config.SEARXNG_BASE_URL.rstrip('/')}/search"
    with httpx.Client(timeout=request_timeout) as client:
        response = client.get(
            url,
            params={"q": query, "format": "json", "safesearch": config.SEARXNG_SAFESEARCH},
        )
        response.raise_for_status()
        payload = response.json()

    results = payload.get("results", [])
    if not results:
        raise RuntimeError("SearXNG mengembalikan hasil kosong.")

    return [
        SearchResult(
            title=result.get("title", ""),
            url=result.get("url", ""),
            snippet=result.get("content", ""),
        )
        for result in results[: config.SEARCH_CANDIDATE_LIMIT]
    ]


def _duckduckgo_provider(query: str, timeout: float | None = None) -> list[SearchResult]:
    """Wrapper agar monkeypatch `_search_ddgs` (test) tetap berlaku setelah registrasi."""
    return _search_ddgs(query, timeout)


def _searxng_provider(query: str, timeout: float | None = None) -> list[SearchResult]:
    """Wrapper agar monkeypatch `_search_searxng` (test) tetap berlaku setelah registrasi."""
    return _search_searxng(query, timeout)


register_search_provider("duckduckgo", _duckduckgo_provider)
register_search_provider("searxng", _searxng_provider)


def _record_provider_attributes(provider_name: str, fallback_used: bool) -> None:
    """
    Catat provider pencarian sebagai atribut span MLflow aktif (best-effort).
    No-op jika MLflow tidak tersedia, tracing nonaktif, atau tidak ada span aktif.
    """
    try:
        import mlflow

        span = mlflow.get_current_active_span()
        if span is not None:
            span.set_attributes(
                {
                    "search.provider": provider_name,
                    "search.fallback_used": fallback_used,
                }
            )
    except Exception:
        pass


def search_web(query: str, timeout: float | None = None) -> list[SearchResult]:
    """Pencarian bertipe dengan provider/fallback dan kuota search_tool."""
    deadline = None if timeout is None else time.monotonic() + timeout
    if deadline is not None and deadline <= time.monotonic():
        raise AgentTimeoutError("Batas waktu request telah tercapai.")
    check_and_increment("search_tool", config.MAX_TOOL_CALLS)
    print(f"\n[Search Tool]: Searching '{query}'...")
    primary = validate_search_provider()
    order = [primary]
    if config.SEARCH_FALLBACK_ENABLED:
        order += [
            name
            for name in _search_providers
            if name != primary and (name != "searxng" or config.SEARXNG_BASE_URL)
        ]
    last_error: Exception | None = None
    for provider_name in order:
        if deadline is None:
            remaining = None
        else:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AgentTimeoutError("Batas waktu request telah tercapai.")
        try:
            results = _rank_and_dedup(
                _search_providers[provider_name](query, remaining),
                config.SEARCH_CANDIDATE_LIMIT,
            )
            if deadline is not None and time.monotonic() >= deadline:
                raise AgentTimeoutError("Batas waktu request telah tercapai.")
            if results:
                _record_provider_attributes(provider_name, fallback_used=provider_name != primary)
                return results
        except AgentTimeoutError:
            raise
        except Exception as exc:
            state = get_run_state()
            if state is not None:
                state.check_deadline()
            last_error = exc
            print(f"[Search Tool]: Provider '{provider_name}' gagal: {exc}")
    if deadline is not None and time.monotonic() >= deadline:
        raise AgentTimeoutError("Batas waktu request telah tercapai.")
    if last_error is not None:
        raise RuntimeError(
            f"[Search Tool]: Tidak dapat melakukan pencarian. Error: {last_error}"
        ) from last_error
    return []
