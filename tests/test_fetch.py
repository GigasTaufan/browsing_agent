"""Regresi batas URL dan pemilihan fallback browser tanpa akses jaringan."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

import config
from run_context import AgentRunState, AgentTimeoutError, get_run_state
from tools import fetch


@pytest.fixture
def fetcher(monkeypatch):
    with AgentRunState():
        monkeypatch.setattr(config, "MAX_TOOL_CALLS", 20)
        monkeypatch.setattr(config, "MAX_URLS_PER_QUERY", 1)
        monkeypatch.setattr(config, "BROWSER_FALLBACK_ENABLED", False)
        monkeypatch.setattr(fetch, "is_url_allowed", Mock(return_value=True))
        monkeypatch.setattr(fetch._rate_limiter, "wait_if_needed", Mock())
        client = Mock(max_retries=3)
        client.fetch.return_value = (200, "text/html", "<html><body>Artikel uji</body></html>")
        monkeypatch.setattr(fetch, "_get_http_fetcher", lambda: client)
        yield client


def test_url_limit_blocks_network_and_resets(fetcher):
    fetch.browse_tool.invoke({"url": "https://example.com/a"})
    fetch.is_url_allowed.reset_mock()
    result = fetch.browse_tool.invoke({"url": "https://example.com/b"})
    assert "[URL Limit]" in result
    fetch.is_url_allowed.assert_not_called()
    fetcher.fetch.assert_called_once_with("https://example.com/a", timeout=None)

    with AgentRunState():
        result = fetch.browse_tool.invoke({"url": "https://example.com/b"})
        assert "Artikel uji" in result
        fetcher.fetch.assert_called_with("https://example.com/b", timeout=None)


def test_failed_fetch_counts_but_same_url_can_retry(fetcher):
    fetcher.fetch.return_value = (0, "", "")
    url = "https://example.com/a"
    assert "Gagal fetch" in fetch.browse_tool.invoke({"url": url})
    assert "Gagal fetch" in fetch.browse_tool.invoke({"url": url})
    assert "[URL Limit]" in fetch.browse_tool.invoke({"url": "https://example.com/b"})
    assert fetcher.fetch.call_count == 2


def test_zero_limit_prevents_network(fetcher, monkeypatch):
    monkeypatch.setattr(config, "MAX_URLS_PER_QUERY", 0)
    assert "[URL Limit]" in fetch.browse_tool.invoke({"url": "https://example.com/a"})
    fetch.is_url_allowed.assert_not_called()
    fetcher.fetch.assert_not_called()


@pytest.mark.parametrize("length, expected", [(499, True), (500, False)])
def test_js_detection_boundary(length, expected):
    assert fetch._is_js_heavy("text/html", "a" * length) is expected


def test_js_detection_uses_configured_threshold(monkeypatch):
    monkeypatch.setattr(config, "BROWSER_JS_HEAVY_MIN_CHARS", 10)

    assert fetch._is_js_heavy("text/html", "a" * 9) is True
    assert fetch._is_js_heavy("text/html", "a" * 10) is False


def test_http_retry_backoff_uses_config(monkeypatch):
    monkeypatch.setattr(config, "FETCH_MAX_RETRIES", 3)
    monkeypatch.setattr(config, "FETCH_BACKOFF_BASE_SECONDS", 3.0)
    fetcher = fetch.HttpFetcher()
    fetcher.client.close()
    fetcher.client = Mock()
    fetcher.client.get.side_effect = httpx.ConnectError("down")
    sleeps: list[float] = []
    monkeypatch.setattr(fetch.time, "sleep", sleeps.append)

    assert fetcher.fetch("https://example.com/a") == (0, "", "")
    assert sleeps == [3.0, 9.0, 27.0]


def test_non_html_does_not_need_browser():
    assert not fetch._is_js_heavy("application/json", "")


def test_short_html_is_parsed_once(fetcher, monkeypatch):
    """Deteksi JS-heavy memakai teks hasil extract_page, bukan parse HTML kedua."""
    monkeypatch.setattr(config, "BROWSER_FALLBACK_ENABLED", False)
    parse = Mock(wraps=fetch.extract_page)
    monkeypatch.setattr(fetch, "extract_page", parse)

    fetch.browse_tool.invoke({"url": "https://example.com/a"})

    assert parse.call_count == 1


def test_internal_url_is_rejected_before_network(fetcher):
    """Guardrail SSRF dicek sebelum tool limit terpakai dan sebelum fetch."""
    result = fetch.browse_tool.invoke({"url": "http://169.254.169.254/latest/meta-data/"})

    assert "Guardrail" in result
    fetcher.fetch.assert_not_called()
    assert get_run_state().tool_calls["browse_tool"] == 0


def test_short_html_uses_browser_fallback(fetcher, monkeypatch):
    monkeypatch.setattr(config, "BROWSER_FALLBACK_ENABLED", True)
    driver = Mock()
    driver.current_url = "https://example.com/a"
    driver.find_element.return_value = SimpleNamespace(text="Artikel dari browser")
    monkeypatch.setattr(fetch, "_get_browser", lambda: driver)
    monkeypatch.setattr(fetch.time, "sleep", lambda _: None)
    result = fetch.browse_tool.invoke({"url": "https://example.com/a"})
    assert "Artikel dari browser" in result
    driver.get.assert_called_once_with("https://example.com/a")


def test_long_html_skips_browser(fetcher, monkeypatch):
    monkeypatch.setattr(config, "BROWSER_FALLBACK_ENABLED", True)
    fetcher.fetch.return_value = (200, "text/html", f"<body>{'artikel ' * 100}</body>")
    browser = Mock()
    monkeypatch.setattr(fetch, "_get_browser", browser)
    assert "artikel" in fetch.browse_tool.invoke({"url": "https://example.com/a"})
    browser.assert_not_called()


def test_browser_access_and_cleanup_are_serialized(fetcher, monkeypatch):
    monkeypatch.setattr(config, "BROWSER_FALLBACK_ENABLED", True)
    fetcher.fetch.return_value = (200, "text/html", "<body>short</body>")
    monkeypatch.setattr(fetch.time, "sleep", lambda _: None)

    active = 0
    maximum_active = 0
    active_lock = threading.Lock()
    first_get_started = threading.Event()
    release_first_get = threading.Event()
    first_body_started = threading.Event()
    release_first_body = threading.Event()
    second_get_started = threading.Event()
    cleanup_started = threading.Event()

    def enter_browser():
        nonlocal active, maximum_active
        with active_lock:
            active += 1
            maximum_active = max(maximum_active, active)

    def leave_browser():
        nonlocal active
        with active_lock:
            active -= 1

    def get(url):
        enter_browser()
        try:
            if url.endswith("/first"):
                first_get_started.set()
                release_first_get.wait(timeout=2)
            else:
                second_get_started.set()
        finally:
            leave_browser()

    def read_body(_by, _name):
        enter_browser()
        try:
            if not first_body_started.is_set():
                first_body_started.set()
                release_first_body.wait(timeout=2)
            return SimpleNamespace(text="Browser article")
        finally:
            leave_browser()

    def quit_browser():
        cleanup_started.set()
        enter_browser()
        leave_browser()

    driver = Mock()
    driver.current_url = "https://example.com/"
    driver.get.side_effect = get
    driver.find_element.side_effect = read_body
    driver.quit.side_effect = quit_browser
    fetch._browser_instance = driver
    monkeypatch.setattr(fetch, "_get_browser", lambda: driver)

    def browse(url):
        with AgentRunState():
            return fetch.browse_tool.invoke({"url": url})

    try:
        with ThreadPoolExecutor(max_workers=3) as executor:
            first = executor.submit(browse, "https://example.com/first")
            assert first_get_started.wait(timeout=1)
            cleanup = executor.submit(fetch.close_browser)
            release_first_get.set()
            assert first_body_started.wait(timeout=1)
            second = executor.submit(browse, "https://example.com/second")
            threading.Event().wait(0.05)
            assert not second_get_started.is_set()
            assert not cleanup_started.is_set()
            release_first_body.set()
            assert "Browser article" in first.result(timeout=2)
            assert "Browser article" in second.result(timeout=2)
            cleanup.result(timeout=2)

        assert maximum_active == 1
        driver.quit.assert_called_once_with()
    finally:
        release_first_body.set()
        release_first_get.set()
        fetch._browser_instance = None


def test_browser_uses_preinstalled_chromedriver_without_download(monkeypatch):
    monkeypatch.setattr(config, "CHROMEDRIVER_PATH", "/usr/bin/chromedriver")
    monkeypatch.setattr(config, "CHROME_BIN", "/usr/bin/chromium")
    monkeypatch.setattr(fetch, "_browser_instance", None)
    monkeypatch.setattr(
        fetch,
        "_get_egress_proxy",
        lambda: SimpleNamespace(url="http://127.0.0.1:9"),
    )
    driver = Mock()
    service = Mock()
    service_factory = Mock(return_value=service)
    chrome_factory = Mock(return_value=driver)
    driver_manager = Mock()
    driver_manager.return_value.install.return_value = "/downloaded/chromedriver"
    monkeypatch.setattr(fetch, "Service", service_factory)
    monkeypatch.setattr(fetch.webdriver, "Chrome", chrome_factory)
    monkeypatch.setattr(fetch, "ChromeDriverManager", driver_manager)

    assert fetch._get_browser() is driver

    service_factory.assert_called_once_with("/usr/bin/chromedriver")
    assert chrome_factory.call_args.kwargs["service"] is service
    assert chrome_factory.call_args.kwargs["options"].binary_location == "/usr/bin/chromium"
    driver.set_page_load_timeout.assert_called_once_with(config.BROWSER_PAGE_LOAD_TIMEOUT)
    driver.set_script_timeout.assert_called_once_with(config.BROWSER_PAGE_LOAD_TIMEOUT)
    driver_manager.assert_not_called()


def test_error_page_is_not_browsed_or_stored_as_source(fetcher, monkeypatch):
    monkeypatch.setattr(config, "BROWSER_FALLBACK_ENABLED", True)
    fetcher.fetch.return_value = (404, "text/html", "<body>Not Found</body>")
    browser = Mock()
    monkeypatch.setattr(fetch, "_get_browser", browser)
    result = fetch.browse_tool.invoke({"url": "https://example.com/missing"})
    assert "HTTP 404" in result
    assert get_run_state().evidence_store.items == []
    browser.assert_not_called()


def _redirect_response(status: int, url: str, location: str) -> Mock:
    response = Mock()
    response.status_code = status
    response.url = url
    response.headers = {"location": location, "content-type": "text/html"}
    response.is_redirect = 300 <= status < 400
    response.text = ""
    return response


def _ok_response(url: str, text: str = "<body>ok</body>") -> Mock:
    response = Mock()
    response.status_code = 200
    response.url = url
    response.headers = {"content-type": "text/html"}
    response.is_redirect = False
    response.text = text
    return response


def test_redirect_to_private_blocked_before_second_request(monkeypatch):
    fetcher = fetch.HttpFetcher()
    fetcher.client.close()
    fetcher.client = Mock()
    fetcher.client.get.return_value = _redirect_response(
        302, "https://public.example/a", "http://169.254.169.254/latest"
    )
    monkeypatch.setattr(
        fetch,
        "is_url_blocked",
        lambda url: (True, "[Guardrail]: alamat privat") if "169.254" in url else (False, ""),
    )

    with pytest.raises(fetch.RedirectBlockedError, match="alamat privat"):
        fetcher.fetch("https://public.example/a")

    assert fetcher.client.get.call_count == 1


def test_redirect_chain_blocks_private_hop(monkeypatch):
    fetcher = fetch.HttpFetcher()
    fetcher.client.close()
    fetcher.client = Mock()
    fetcher.client.get.side_effect = [
        _redirect_response(302, "https://public.example/a", "https://public2.example/b"),
        _redirect_response(302, "https://public2.example/b", "http://10.0.0.1/"),
    ]
    monkeypatch.setattr(
        fetch,
        "is_url_blocked",
        lambda url: (True, "[Guardrail]: alamat privat") if "10.0.0.1" in url else (False, ""),
    )

    with pytest.raises(fetch.RedirectBlockedError, match="alamat privat"):
        fetcher.fetch("https://public.example/a")

    assert fetcher.client.get.call_count == 2


def test_redirect_records_final_url_for_browser_preflight(monkeypatch):
    fetcher = fetch.HttpFetcher()
    fetcher.client.close()
    fetcher.client = Mock()
    fetcher.client.get.side_effect = [
        _redirect_response(302, "https://public.example/a", "https://final.example/page"),
        _ok_response("https://final.example/page"),
    ]
    monkeypatch.setattr(fetch, "is_url_blocked", lambda url: (False, ""))

    status, content_type, text = fetcher.fetch("https://public.example/a")

    assert (status, content_type, text) == (200, "text/html", "<body>ok</body>")
    assert fetcher.last_url == "https://final.example/page"


def test_redirect_limit_stops_loop(monkeypatch):
    fetcher = fetch.HttpFetcher()
    fetcher.client.close()
    fetcher.client = Mock()
    fetcher.max_redirects = 2
    fetcher.client.get.side_effect = [
        _redirect_response(302, "https://a.example/", "https://b.example/"),
        _redirect_response(302, "https://b.example/", "https://c.example/"),
        _redirect_response(302, "https://c.example/", "https://d.example/"),
    ]
    monkeypatch.setattr(fetch, "is_url_blocked", lambda url: (False, ""))

    with pytest.raises(fetch.RedirectBlockedError, match="Terlalu banyak redirect"):
        fetcher.fetch("https://a.example/")

    assert fetcher.client.get.call_count == 3


def test_browse_tool_returns_guardrail_on_blocked_redirect(fetcher):
    fetcher.fetch.side_effect = fetch.RedirectBlockedError("[Guardrail]: alamat privat")

    result = fetch.browse_tool.invoke({"url": "https://example.com/a"})

    assert "Guardrail" in result
    assert get_run_state().evidence_store.items == []


def test_browser_fallback_uses_validated_final_url(fetcher, monkeypatch):
    monkeypatch.setattr(config, "BROWSER_FALLBACK_ENABLED", True)
    fetcher.fetch.return_value = (200, "text/html", "<body>short</body>")
    fetcher.last_url = "https://final.example/page"
    driver = Mock()
    driver.current_url = "https://final.example/page"
    driver.find_element.return_value = SimpleNamespace(text="Browser article")
    monkeypatch.setattr(fetch, "_get_browser", lambda: driver)
    monkeypatch.setattr(fetch, "is_url_blocked", lambda url: (False, ""))

    result = fetch.browse_tool.invoke({"url": "https://example.com/a"})

    assert "Browser article" in result
    driver.get.assert_called_once_with("https://final.example/page")


def test_browser_redirect_to_private_is_not_stored(fetcher, monkeypatch):
    monkeypatch.setattr(config, "BROWSER_FALLBACK_ENABLED", True)
    fetcher.fetch.return_value = (200, "text/html", "<body>short</body>")
    fetcher.last_url = "https://public.example/page"
    driver = Mock()
    driver.current_url = "http://127.0.0.1/admin"
    driver.find_element.return_value = SimpleNamespace(text="internal secret")
    monkeypatch.setattr(fetch, "_get_browser", lambda: driver)
    monkeypatch.setattr(
        fetch,
        "is_url_blocked",
        lambda url: (True, "[Guardrail]: alamat internal") if "127.0.0.1" in url else (False, ""),
    )

    result = fetch.browse_tool.invoke({"url": "https://public.example/page"})

    assert "Guardrail" in result
    assert get_run_state().evidence_store.items == []


def test_browser_blocks_internal_hostnames(monkeypatch):
    monkeypatch.setattr(config, "CHROMEDRIVER_PATH", "/usr/bin/chromedriver")
    monkeypatch.setattr(config, "CHROME_BIN", "/usr/bin/chromium")
    monkeypatch.setattr(fetch, "_browser_instance", None)
    monkeypatch.setattr(
        fetch,
        "_get_egress_proxy",
        lambda: SimpleNamespace(url="http://127.0.0.1:9"),
    )
    driver = Mock()
    chrome_factory = Mock(return_value=driver)
    monkeypatch.setattr(fetch, "Service", Mock())
    monkeypatch.setattr(fetch.webdriver, "Chrome", chrome_factory)

    try:
        assert fetch._get_browser() is driver
        options = chrome_factory.call_args.kwargs["options"]
        rules = [
            argument
            for argument in options.arguments
            if argument.startswith("--host-resolver-rules=")
        ]
        assert rules
        for host in ("api", "redis", "searxng", "nginx", "localhost", "host.docker.internal"):
            assert f"MAP {host} ~NOTFOUND" in rules[0]
        assert "--proxy-server=http://127.0.0.1:9" in options.arguments
        assert "--proxy-bypass-list=<-loopback>" in options.arguments
        assert "--disable-quic" in options.arguments
    finally:
        fetch._browser_instance = None


def test_final_url_is_read_from_thread_local_fetcher(fetcher, monkeypatch):
    class FinalUrlFetcher:
        max_retries = 1
        last_url = "https://final.example/page"

        def fetch(self, url, timeout=None):
            return 200, "text/html", "<body>short</body>"

    monkeypatch.setattr(fetch, "_get_http_fetcher", lambda: FinalUrlFetcher())
    monkeypatch.setattr(config, "BROWSER_FALLBACK_ENABLED", True)
    driver = Mock()
    driver.current_url = "https://final.example/page"
    driver.find_element.return_value = SimpleNamespace(text="Browser article")
    monkeypatch.setattr(fetch, "_get_browser", lambda: driver)
    monkeypatch.setattr(fetch, "is_url_blocked", lambda url: (False, ""))

    result = fetch.browse_tool.invoke({"url": "https://example.com/a"})

    assert "Browser article" in result


@pytest.mark.parametrize("current_url", [None, ""], ids=["none", "empty"])
def test_browser_missing_current_url_is_not_stored(fetcher, monkeypatch, current_url):
    monkeypatch.setattr(config, "BROWSER_FALLBACK_ENABLED", True)
    fetcher.fetch.return_value = (200, "text/html", "<body>short</body>")
    fetcher.last_url = "https://public.example/page"
    driver = Mock()
    driver.current_url = current_url
    driver.find_element.return_value = SimpleNamespace(text="internal secret")
    monkeypatch.setattr(fetch, "_get_browser", lambda: driver)
    monkeypatch.setattr(fetch, "is_url_blocked", lambda url: (False, ""))

    result = fetch.browse_tool.invoke({"url": "https://public.example/page"})

    assert "tidak dapat diverifikasi" in result
    assert get_run_state().evidence_store.items == []


def test_http_client_disables_automatic_redirects():
    fetcher = fetch.HttpFetcher()
    try:
        assert fetcher.client.follow_redirects is False
    finally:
        fetcher.client.close()


def test_real_client_does_not_follow_redirect(monkeypatch):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        if len(calls) == 1:
            return httpx.Response(
                302,
                headers={"location": "https://private.example/"},
                request=request,
            )
        return httpx.Response(200, text="followed", request=request)

    fetcher = fetch.HttpFetcher()
    fetcher.client.close()
    fetcher.client = httpx.Client(
        transport=httpx.MockTransport(handler),
        follow_redirects=False,
    )
    monkeypatch.setattr(
        fetch,
        "is_url_blocked",
        lambda url: (True, "[Guardrail]: blocked") if "private.example" in url else (False, ""),
    )

    with pytest.raises(fetch.RedirectBlockedError, match="blocked"):
        fetcher.fetch("https://public.example/")

    assert len(calls) == 1


def test_http_fetcher_exposes_proxy_url():
    fetcher = fetch.HttpFetcher(proxy_url="http://127.0.0.1:9")
    try:
        assert fetcher.proxy_url == "http://127.0.0.1:9"
    finally:
        fetcher.client.close()


def test_http_fetcher_is_thread_local(monkeypatch):
    monkeypatch.setattr(
        fetch,
        "_get_egress_proxy",
        lambda: SimpleNamespace(url="http://127.0.0.1:9"),
    )
    monkeypatch.setattr(fetch._fetcher_local, "instance", None, raising=False)

    fetcher = fetch._get_http_fetcher()
    try:
        assert fetch._get_http_fetcher() is fetcher
        assert fetcher.proxy_url == "http://127.0.0.1:9"
    finally:
        fetch.close_http_fetcher()


def test_fetcher_cleanup_closes_egress_proxy(monkeypatch):
    calls = []
    monkeypatch.setattr(fetch, "close_http_fetcher", lambda: calls.append("http"))
    monkeypatch.setattr(fetch, "close_browser", lambda: calls.append("browser"))
    monkeypatch.setattr(fetch, "close_egress_proxy", lambda: calls.append("proxy"))

    fetch.fetcher_cleanup()

    assert calls == ["http", "browser", "proxy"]


def test_browse_tool_fetches_concurrently_without_global_lock(monkeypatch):
    barrier = threading.Barrier(2, timeout=2)

    class BlockingFetcher:
        max_retries = 1
        last_url = "https://example.com/article"

        def fetch(self, url, timeout=None):
            barrier.wait()
            return 200, "text/html", "<html><body>Artikel paralel</body></html>"

    monkeypatch.setattr(fetch, "_get_http_fetcher", lambda: BlockingFetcher())
    monkeypatch.setattr(fetch, "is_url_blocked", lambda url: (False, ""))
    monkeypatch.setattr(fetch, "is_url_allowed", lambda url, timeout=None, rate_limiter=None: True)
    monkeypatch.setattr(fetch._rate_limiter, "wait_if_needed", lambda url: None)
    monkeypatch.setattr(config, "BROWSER_FALLBACK_ENABLED", False)
    monkeypatch.setattr(config, "MAX_URLS_PER_QUERY", 2)

    def invoke(url: str) -> str:
        with AgentRunState():
            return fetch.browse_tool.invoke({"url": url})

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(invoke, ["https://example.com/a", "https://example.com/b"]))

    assert all("Artikel paralel" in result for result in results)


def test_get_http_fetcher_fails_closed_when_proxy_start_fails(monkeypatch):
    monkeypatch.setattr(fetch._fetcher_local, "instance", None, raising=False)
    monkeypatch.setattr(fetch, "_egress_proxy", None)
    monkeypatch.setattr(fetch, "EgressProxy", Mock(side_effect=OSError("bind failed")))

    with pytest.raises(OSError, match="bind failed"):
        fetch._get_http_fetcher()

    assert getattr(fetch._fetcher_local, "instance", None) is None
    assert fetch._egress_proxy is None


def test_fetch_uses_remaining_timeout():
    fetcher = fetch.HttpFetcher()
    fetcher.client.close()
    fetcher.client = Mock()
    fetcher.client.get.return_value = _ok_response("https://example.com/")

    status, _content_type, _text = fetcher.fetch("https://example.com/", timeout=5)

    assert status == 200
    call_timeout = fetcher.client.get.call_args.kwargs["timeout"]
    assert 0 < call_timeout <= 5


def test_fetch_rejects_expired_deadline():
    fetcher = fetch.HttpFetcher()
    fetcher.client.close()
    fetcher.client = Mock()

    with pytest.raises(AgentTimeoutError):
        fetcher.fetch("https://example.com/", timeout=0)

    fetcher.client.get.assert_not_called()


def test_browse_tool_stops_before_network_when_deadline_expired(fetcher):
    with AgentRunState(deadline=time.monotonic() - 1):
        with pytest.raises(AgentTimeoutError):
            fetch.browse_tool.invoke({"url": "https://example.com/a"})

    fetcher.fetch.assert_not_called()


def test_browser_fallback_sets_page_and_script_timeouts(fetcher, monkeypatch):
    monkeypatch.setattr(config, "BROWSER_FALLBACK_ENABLED", True)
    fetcher.fetch.return_value = (200, "text/html", "<body>short</body>")
    fetcher.last_url = "https://final.example/page"
    driver = Mock()
    driver.current_url = "https://final.example/page"
    driver.find_element.return_value = SimpleNamespace(text="Browser article")
    monkeypatch.setattr(fetch, "_get_browser", lambda: driver)
    monkeypatch.setattr(fetch, "is_url_blocked", lambda url: (False, ""))

    result = fetch.browse_tool.invoke({"url": "https://example.com/a"})

    assert "Browser article" in result
    driver.set_page_load_timeout.assert_called_once_with(config.BROWSER_PAGE_LOAD_TIMEOUT)
    driver.set_script_timeout.assert_called_once_with(config.BROWSER_PAGE_LOAD_TIMEOUT)


def test_browse_tool_waits_once_for_page_when_robots_cached(fetcher, monkeypatch):
    limiter = Mock()
    monkeypatch.setattr(fetch, "_rate_limiter", limiter)
    monkeypatch.setattr(fetch, "is_url_allowed", Mock(return_value=True))

    result = fetch.browse_tool.invoke({"url": "https://example.com/a"})

    assert "Artikel uji" in result
    limiter.wait_if_needed.assert_called_once_with("https://example.com/a")


def test_browser_timeout_while_waiting_for_lock(fetcher, monkeypatch):
    monkeypatch.setattr(config, "BROWSER_FALLBACK_ENABLED", True)
    fetcher.fetch.return_value = (200, "text/html", "<body>short</body>")
    fetcher.last_url = "https://final.example/page"
    driver = Mock()
    driver.current_url = "https://final.example/page"
    driver.find_element.return_value = SimpleNamespace(text="Browser article")
    monkeypatch.setattr(fetch, "_get_browser", lambda: driver)
    monkeypatch.setattr(fetch, "is_url_blocked", lambda url: (False, ""))
    lock = fetch._browser_lock
    lock.acquire()
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:

            def run():
                with AgentRunState(deadline=time.monotonic() + 0.05):
                    return fetch.browse_tool.invoke({"url": "https://example.com/a"})

            future = pool.submit(run)
            time.sleep(0.1)
            lock.release()
            with pytest.raises(AgentTimeoutError):
                future.result(timeout=2)
        driver.get.assert_not_called()
    finally:
        if lock.locked():
            lock.release()
