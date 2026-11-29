"""
Unit test untuk policy/robots.py.
Mock urllib.request untuk menghindari request HTTP nyata.
"""

import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch

import pytest

import policy.robots as robots
from policy.robots import is_url_allowed
from run_context import AgentTimeoutError


@pytest.fixture(autouse=True)
def clear_cache():
    """Bersihkan cache robots.txt sebelum setiap test."""
    robots._robots_cache.clear()
    robots._cache_timestamp.clear()


def test_robots_allow(mock_urlopen):
    """URL yang diizinkan harus return True."""
    robots_content = "User-agent: *\nAllow: /\nDisallow: /admin"
    mock_urlopen(robots_content)

    allowed = is_url_allowed("https://example.com/page")
    assert allowed is True


def test_robots_disallow(mock_urlopen):
    """URL yang tidak diizinkan harus return False."""
    robots_content = "User-agent: *\nDisallow: /admin/\nAllow: /"
    mock_urlopen(robots_content)

    blocked = is_url_allowed("https://example.com/admin/secrets")
    assert blocked is False


def test_robots_allow_specific_path(mock_urlopen):
    """Path yang tidak ada di Disallow harus diizinkan."""
    robots_content = "User-agent: *\nDisallow: /admin\nAllow: /public"
    mock_urlopen(robots_content)

    allowed = is_url_allowed("https://example.com/public/data")
    assert allowed is True


def test_robots_fetch_error(capsys):
    """Jika gagal fetch robots.txt, anggap diizinkan (fail-open default)."""
    with patch("policy.robots._open_robots", side_effect=Exception("timeout")):
        allowed = is_url_allowed("https://example.com/page")
    assert allowed is True
    captured = capsys.readouterr()
    assert "Gagal mengambil" in captured.out


def test_robots_fetch_error_fail_closed(monkeypatch):
    """ROBOTS_FAIL_OPEN=false: error fetch (non-404) menolak URL."""
    monkeypatch.setattr("policy.robots.config.ROBOTS_FAIL_OPEN", False)

    with patch("policy.robots._open_robots", side_effect=Exception("timeout")):
        allowed = is_url_allowed("https://example.com/page")

    assert allowed is False


def test_robots_404_allows_even_when_fail_closed(monkeypatch):
    """404 = robots.txt tidak ada; RFC 9309: semua diizinkan meski fail-closed."""
    monkeypatch.setattr("policy.robots.config.ROBOTS_FAIL_OPEN", False)
    error = urllib.error.HTTPError("https://example.com/robots.txt", 404, "Not Found", None, None)

    with patch("policy.robots._open_robots", side_effect=error):
        allowed = is_url_allowed("https://example.com/page")

    assert allowed is True


@pytest.mark.parametrize("fail_open, expected", [(True, True), (False, False)])
def test_robots_parse_error_follows_policy(monkeypatch, fail_open, expected):
    """Error parsing can_fetch mengikuti ROBOTS_FAIL_OPEN."""
    monkeypatch.setattr("policy.robots.config.ROBOTS_FAIL_OPEN", fail_open)

    broken_parser = MagicMock()
    broken_parser.allow_all = False
    broken_parser.can_fetch.side_effect = Exception("parse error")

    with patch("policy.robots.get_robots_parser", return_value=broken_parser):
        allowed = is_url_allowed("https://example.com/page")

    assert allowed is expected


def test_redirect_to_private_is_rejected(monkeypatch):
    monkeypatch.setattr(
        "policy.robots.is_url_blocked",
        lambda url: (True, "[Guardrail]: alamat internal") if "127.0.0.1" in url else (False, ""),
    )
    handler = robots._SafeRedirectHandler()
    request = urllib.request.Request("https://example.com/robots.txt")

    with pytest.raises(urllib.error.HTTPError, match="Redirect ditolak"):
        handler.redirect_request(
            request,
            None,
            302,
            "Found",
            {"location": "http://127.0.0.1/robots.txt"},
            "http://127.0.0.1/robots.txt",
        )


def test_redirect_to_public_is_allowed(monkeypatch):
    monkeypatch.setattr("policy.robots.is_url_blocked", lambda url: (False, ""))
    handler = robots._SafeRedirectHandler()
    request = urllib.request.Request("https://example.com/robots.txt")

    redirected = handler.redirect_request(
        request,
        None,
        302,
        "Found",
        {"location": "/robots.txt"},
        "/robots.txt",
    )

    assert redirected.full_url == "https://example.com/robots.txt"


def test_redirect_handler_uses_configured_limit(monkeypatch):
    monkeypatch.setattr(robots.config, "FETCH_MAX_REDIRECTS", 3)

    handler = robots._SafeRedirectHandler()

    assert handler.max_redirections == 3


def test_robots_deadline_expired_raises():
    with pytest.raises(AgentTimeoutError):
        is_url_allowed("https://example.com/page", timeout=0)


def test_robots_cache_miss_waits_for_rate_limit(mock_urlopen):
    limiter = MagicMock()
    mock_urlopen("User-agent: *\nAllow: /\n")

    assert is_url_allowed("https://example.com/page", rate_limiter=limiter) is True
    limiter.wait_if_needed.assert_called_once_with("https://example.com/robots.txt")

    limiter.reset_mock()
    assert is_url_allowed("https://example.com/other", rate_limiter=limiter) is True
    limiter.wait_if_needed.assert_not_called()


def test_open_robots_uses_safe_redirect_handler(monkeypatch):
    captured = {}

    class Opener:
        def open(self, request, timeout):
            captured["request"] = request
            captured["timeout"] = timeout
            return MagicMock()

    def fake_build_opener(handler):
        captured["handler"] = handler
        return Opener()

    monkeypatch.setattr(robots.urllib.request, "build_opener", fake_build_opener)
    request = urllib.request.Request("https://example.com/robots.txt")

    response = robots._open_robots(request)

    assert isinstance(captured["handler"], robots._SafeRedirectHandler)
    assert captured["request"] is request
    assert captured["timeout"] == robots.config.REQUEST_TIMEOUT
    assert response is not None


def test_robots_cache_is_bounded_lru(monkeypatch):
    monkeypatch.setattr(robots.config, "ROBOTS_CACHE_MAX_ENTRIES", 2)
    parser = MagicMock()
    parser.allow_all = False
    monkeypatch.setattr(robots, "_fetch_robots_txt", lambda *args, **kwargs: parser)

    for domain in ("a.example", "b.example", "c.example"):
        assert robots.get_robots_parser(f"https://{domain}/") is parser

    assert list(robots._robots_cache) == ["b.example", "c.example"]
    assert set(robots._cache_timestamp) == {"b.example", "c.example"}


def test_robots_cache_is_thread_safe_and_bounded(monkeypatch):
    monkeypatch.setattr(robots.config, "ROBOTS_CACHE_MAX_ENTRIES", 4)
    parser = MagicMock()
    parser.allow_all = False
    monkeypatch.setattr(robots, "_fetch_robots_txt", lambda *args, **kwargs: parser)
    domains = [f"site-{index}.example" for index in range(16)]

    with ThreadPoolExecutor(max_workers=8) as pool:
        parsers = list(
            pool.map(
                lambda domain: robots.get_robots_parser(f"https://{domain}/"),
                domains,
            )
        )

    assert parsers == [parser] * len(domains)
    assert len(robots._robots_cache) == 4
    assert len(robots._cache_timestamp) == 4


# --- Helper fixture ---
@pytest.fixture
def mock_urlopen(monkeypatch):
    """Fixture untuk mock `_open_robots` dengan robots.txt content."""

    def _mock(content: str):
        def side_effect(req, **kwargs):
            # Return a mock response with a read() method
            mock_resp = MagicMock()
            mock_resp.read.return_value = content.encode("utf-8")
            mock_resp.__enter__ = lambda s: s
            mock_resp.__exit__ = lambda s, *a: False
            return mock_resp

        monkeypatch.setattr("policy.robots._open_robots", side_effect)

    return _mock
