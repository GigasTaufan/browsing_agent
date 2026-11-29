"""
Tool browsing halaman web.
Strategi: HTTP-first (httpx), fallback ke Selenium untuk JS-heavy pages.
Browser session di-reuse (tidak launch per URL).
Mematuhi robots.txt, rate limit, dan guardrails.
"""

import threading
import time
from urllib.parse import urljoin

import httpx
from langchain.tools import tool
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager

import config
from policy.egress import EgressProxy
from policy.guardrails import is_url_blocked
from policy.rate_limit import DomainRateLimiter
from policy.robots import is_url_allowed
from run_context import (
    AgentTimeoutError,
    ToolLimitReached,
    block_domain_for_run,
    check_and_increment,
    get_run_state,
    is_domain_blocked_for_run,
)
from tools.extract import extract_page


class RedirectBlockedError(Exception):
    """Redirect menuju URL yang diblokir guardrail."""


# --- Singleton Browser Session ---
_browser_instance: webdriver.Chrome | None = None
_browser_lock = threading.Lock()


def _get_browser() -> webdriver.Chrome:
    """Mengembalikan instance browser Chrome (singleton). Launch once, reuse many."""
    global _browser_instance
    if _browser_instance is None:
        print("[Browser Fetcher]: Meluncurkan Chrome (headless)...")
        chrome_options = Options()
        chrome_binary = config.CHROME_BIN
        if chrome_binary:
            chrome_options.binary_location = chrome_binary
        chrome_options.add_argument("--headless=new")
        chrome_options.add_argument("--no-sandbox")
        chrome_options.add_argument("--disable-dev-shm-usage")
        chrome_options.add_argument(f"--user-agent={config.USER_AGENT}")
        chrome_options.add_argument(f"--proxy-server={_get_egress_proxy().url}")
        chrome_options.add_argument("--proxy-bypass-list=<-loopback>")
        chrome_options.add_argument("--disable-quic")
        internal_hosts = (
            "api",
            "redis",
            "searxng",
            "nginx",
            "localhost",
            "host.docker.internal",
        )
        host_rules = ", ".join(f"MAP {host} ~NOTFOUND" for host in internal_hosts)
        chrome_options.add_argument(f"--host-resolver-rules={host_rules}")

        chromedriver_path = config.CHROMEDRIVER_PATH
        if chromedriver_path:
            service = Service(chromedriver_path)
        else:
            service = Service(ChromeDriverManager().install())
        driver = webdriver.Chrome(service=service, options=chrome_options)
        driver.set_page_load_timeout(config.BROWSER_PAGE_LOAD_TIMEOUT)
        driver.set_script_timeout(config.BROWSER_PAGE_LOAD_TIMEOUT)
        _browser_instance = driver
    return _browser_instance


def close_browser() -> None:
    """Menutup instance browser. Panggil saat program exit."""
    global _browser_instance
    with _browser_lock:
        if _browser_instance is not None:
            print("[Browser Fetcher]: Menutup Chrome...")
            driver, _browser_instance = _browser_instance, None
            driver.quit()


# --- HTTP Fetcher ---
class HttpFetcher:
    """Fetcher berbasis HTTP dengan timeout, retry, dan exponential backoff."""

    def __init__(self, proxy_url: str | None = None):
        self.proxy_url = proxy_url
        self.client = httpx.Client(
            headers={"User-Agent": config.USER_AGENT},
            timeout=config.REQUEST_TIMEOUT,
            follow_redirects=False,
            proxy=proxy_url,
            trust_env=proxy_url is None,
        )
        self.max_retries = config.FETCH_MAX_RETRIES
        self.max_redirects = config.FETCH_MAX_REDIRECTS
        self.last_url: str | None = None

    def fetch(self, url: str, timeout: float | None = None) -> tuple[int, str, str]:
        """
        Fetch URL via HTTP.

        Returns:
            (status_code, content_type, content_text)
        """
        deadline = None if timeout is None else time.monotonic() + timeout
        self.last_url = None
        for attempt in range(1, self.max_retries + 1):
            current = url
            try:
                for hop in range(self.max_redirects + 1):
                    if deadline is None:
                        request_timeout: float = config.REQUEST_TIMEOUT
                    else:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise AgentTimeoutError("Batas waktu request telah tercapai.")
                        request_timeout = min(config.REQUEST_TIMEOUT, remaining)
                    response = self.client.get(current, timeout=request_timeout)
                    content_type = response.headers.get("content-type", "").lower()
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            self.last_url = str(response.url)
                            return response.status_code, content_type, response.text
                        next_url = urljoin(str(response.url), location)
                        blocked, reason = is_url_blocked(next_url)
                        if blocked:
                            raise RedirectBlockedError(reason)
                        if hop >= self.max_redirects:
                            raise RedirectBlockedError(
                                f"[Guardrail]: Terlalu banyak redirect "
                                f"(maksimum {self.max_redirects})."
                            )
                        current = next_url
                        continue
                    self.last_url = str(response.url)
                    return response.status_code, content_type, response.text

            except AgentTimeoutError:
                raise

            except RedirectBlockedError:
                raise

            except (httpx.TimeoutException, httpx.ConnectError) as e:
                if deadline is None:
                    wait = config.FETCH_BACKOFF_BASE_SECONDS**attempt
                else:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise AgentTimeoutError("Batas waktu request telah tercapai.") from e
                    wait = min(config.FETCH_BACKOFF_BASE_SECONDS**attempt, remaining)
                print(
                    f"[HTTP Fetch]: Retry {attempt}/{self.max_retries} untuk {url} (error: {e}). Menunggu {wait}s..."
                )
                time.sleep(wait)

            except Exception as e:
                print(f"[HTTP Fetch]: Gagal fetch {url}: {e}")
                return 0, "", ""

        # Semua retry gagal
        return 0, "", ""

    def close(self) -> None:
        """Menutup HTTP client."""
        self.client.close()


# Klien HTTP per thread: tidak ada lock di sekitar network I/O, sehingga fetch
# dari beberapa run dapat berjalan paralel. Klien didaftarkan agar bisa ditutup
# saat shutdown.
_fetcher_local = threading.local()
_fetcher_clients: set[HttpFetcher] = set()
_fetcher_clients_lock = threading.Lock()

_egress_proxy: EgressProxy | None = None
_egress_proxy_lock = threading.Lock()


def _get_egress_proxy() -> EgressProxy:
    """Mulai proxy egress lokal sekali; kegagalan startup bersifat fatal untuk fetch."""
    global _egress_proxy
    with _egress_proxy_lock:
        if _egress_proxy is None:
            _egress_proxy = EgressProxy()
        return _egress_proxy


def close_egress_proxy() -> None:
    """Hentikan proxy egress jika sudah berjalan."""
    global _egress_proxy
    with _egress_proxy_lock:
        if _egress_proxy is not None:
            _egress_proxy.close()
            _egress_proxy = None


def _get_http_fetcher() -> HttpFetcher:
    """Mengembalikan HttpFetcher milik thread ini (dibuat sekali per thread)."""
    fetcher = getattr(_fetcher_local, "instance", None)
    if fetcher is None:
        fetcher = HttpFetcher(proxy_url=_get_egress_proxy().url)
        _fetcher_local.instance = fetcher
        with _fetcher_clients_lock:
            _fetcher_clients.add(fetcher)
    return fetcher


def close_http_fetcher() -> None:
    """Menutup semua HTTP fetcher yang sudah dibuat."""
    with _fetcher_clients_lock:
        clients = list(_fetcher_clients)
        _fetcher_clients.clear()
    for fetcher in clients:
        fetcher.close()
    _fetcher_local.instance = None


# Global rate limiter
_rate_limiter = DomainRateLimiter()


def _is_js_heavy(content_type: str, body_text: str) -> bool:
    """
    Deteksi halaman yang mungkin perlu browser (JS-heavy).

    Heuristik: HTML dengan teks bersih < BROWSER_JS_HEAVY_MIN_CHARS. `body_text` adalah
    teks yang sudah diekstrak `extract_page`, agar HTML tidak diparse dua kali.
    """
    if "html" not in content_type:
        return False  # Bukan HTML — tidak ada gunanya pakai browser

    return len(body_text) < config.BROWSER_JS_HEAVY_MIN_CHARS


@tool(
    "browse_tool",
    description="Buka URL dengan HTTP-first (fallback browser) dan ambil teks dari <body>.",
)
def browse_tool(url: str) -> str:
    """
    Mengambil konten dari URL menggunakan HTTP-first strategy.
    Fallback ke Selenium jika halaman JS-heavy.
    Mematuhi: limit tool, guardrails, robots.txt, rate limit.
    """
    # 1) Guardrails + cek domain yang sudah diblokir (403/429) untuk query ini
    blocked, reason = is_url_blocked(url)
    if blocked:
        return reason
    if is_domain_blocked_for_run(url):
        return "[Browser Tool]: Domain ini sudah diblokir untuk query ini (403/429 sebelumnya)."

    state = get_run_state()
    if state is not None:
        state.check_deadline()

    # 2) Tool limit check
    try:
        check_and_increment("browse_tool", config.MAX_TOOL_CALLS)
    except ToolLimitReached as e:
        return str(e)

    # Batasi URL unik sebelum akses jaringan, termasuk pengecekan robots.txt.
    if state is not None and url not in state.urls_fetched:
        if len(state.urls_fetched) >= config.MAX_URLS_PER_QUERY:
            return (
                f"[URL Limit]: Batas URL untuk query ini telah tercapai "
                f"(maksimum {config.MAX_URLS_PER_QUERY} URL unik)."
            )

    # 3) Robots.txt check (cache miss memakai limiter; cache hit tidak)
    remaining = state.remaining_seconds() if state is not None else None
    if not is_url_allowed(url, timeout=remaining, rate_limiter=_rate_limiter):
        return f"[Robots Policy]: URL '{url}' tidak diizinkan oleh robots.txt."
    if state is not None:
        state.check_deadline()

    # 4) Rate limit for the page request (robots request sudah dihitung sendiri)
    _rate_limiter.wait_if_needed(url)

    # Percobaan gagal tetap memakai kuota; retry/fallback URL yang sama tidak.
    if state is not None:
        state.urls_fetched.add(url)

    # 5) HTTP fetch (primary); klien per thread, tanpa lock network global.
    print(f"\n[Browser Tool]: Fetching {url} via HTTP...")
    fetcher = _get_http_fetcher()
    try:
        remaining = state.remaining_seconds() if state is not None else None
        status, content_type, html = fetcher.fetch(url, timeout=remaining)
        fetched_url = fetcher.last_url
    except RedirectBlockedError as e:
        return str(e)

    if status == 0:
        return f"[Browser Tool]: Gagal fetch {url} setelah {fetcher.max_retries} retry."

    if status in (403, 429):
        block_domain_for_run(url)
        return (
            f"[Browser Tool]: Server menolak request ({status}). "
            "Mungkin terkena rate limit atau blokir."
        )

    if not 200 <= status < 300:
        return f"[Browser Tool]: HTTP {status}; halaman gagal tidak dipakai sebagai sumber."

    # 6) Skip non-HTML content
    if "html" not in content_type:
        return (
            f"[Browser Tool]: Content-Type '{content_type}' bukan HTML. "
            "Skip konten non-halaman web."
        )

    # 7) Ekstraksi sekali; HTML tidak diparse ulang untuk deteksi JS-heavy.
    extracted = extract_page(html, url, status_code=status)
    if config.BROWSER_FALLBACK_ENABLED and _is_js_heavy(content_type, extracted.main_text):
        final_url = fetched_url if isinstance(fetched_url, str) and fetched_url else url
        blocked, reason = is_url_blocked(final_url)
        if blocked:
            return reason
        print("[Browser Tool]: Teks halaman terlalu pendek, mencoba fallback via Selenium...")
        try:
            with _browser_lock:
                driver = _get_browser()
                if state is not None:
                    state.check_deadline()
                remaining = state.remaining_seconds() if state is not None else None
                page_timeout: float = config.BROWSER_PAGE_LOAD_TIMEOUT
                if remaining is not None:
                    page_timeout = min(page_timeout, remaining)
                if page_timeout <= 0:
                    raise AgentTimeoutError("Batas waktu request telah tercapai.")
                driver.set_page_load_timeout(page_timeout)
                driver.set_script_timeout(page_timeout)
                driver.get(final_url)
                if state is not None:
                    state.check_deadline()
                remaining = state.remaining_seconds() if state is not None else None
                wait_timeout: float = config.BROWSER_WAIT_TIMEOUT
                if remaining is not None:
                    wait_timeout = min(wait_timeout, remaining)
                if wait_timeout <= 0:
                    raise AgentTimeoutError("Batas waktu request telah tercapai.")
                body_element = WebDriverWait(driver, wait_timeout).until(
                    EC.presence_of_element_located((By.TAG_NAME, "body"))
                )
                current_url = getattr(driver, "current_url", None)
                if not isinstance(current_url, str) or not current_url:
                    return "[Guardrail]: URL akhir browser tidak dapat diverifikasi."
                blocked, reason = is_url_blocked(current_url)
                if blocked:
                    return reason
                body_text = body_element.text
                cleaned = " ".join(body_text.split())

            # Fallback HTML: tidak ada raw HTML dari Selenium, simulasi body
            fallback_html = f"<html><body>{body_text}</body></html>"
            extracted = extract_page(fallback_html, url, status_code=200)
            _store_evidence(extracted)

            print(f"[Browser Tool]: Sukses fetch via fallback browser ({len(cleaned)} chars).")
            return _truncated_for_llm(extracted)
        except AgentTimeoutError:
            raise
        except Exception as e:
            return f"[Browser Tool]: Fallback browser gagal: {e}"

    # 8) Store evidence
    _store_evidence(extracted)

    print(f"[Browser Tool]: Sukses fetch via HTTP ({len(extracted.main_text)} chars).")
    return _truncated_for_llm(extracted)


def _store_evidence(extracted) -> None:
    """Simpan hasil ekstraksi ke evidence store di state query ini."""
    state = get_run_state()
    if state is not None:
        state.evidence_store.add(extracted)


def _truncated_for_llm(extracted, max_chars: int | None = None) -> str:
    """
    Konversi extracted page ke string yang siap dikirim ke LLM.
    Termasuk title + text (truncate jika terlalu panjang).
    """
    if max_chars is None:
        max_chars = config.FETCH_MAX_CONTENT_CHARS
    parts = []
    if extracted.title:
        parts.append(f"Judul: {extracted.title}")
    parts.append(f"URL: {extracted.url}")
    if extracted.headings:
        parts.append(f"Headings: {' | '.join(extracted.headings[: config.FETCH_MAX_HEADINGS])}")
    text = extracted.main_text[:max_chars]
    parts.append(f"Konten:\n{text}")
    return "\n\n".join(parts)


def fetcher_cleanup() -> None:
    """Panggil ini saat program exit untuk menutup semua session."""
    close_http_fetcher()
    close_browser()
    close_egress_proxy()
