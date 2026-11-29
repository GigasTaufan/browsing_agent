"""Contract tests for the authenticated API without LLM or network access."""

import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

import config
from api import create_app
from policy.inbound_rate_limit import RateLimitDecision
from run_context import AgentTimeoutError
from tests.research_helpers import research_decision
from tools import fetch as fetch_module
from tools import search as search_module

API_KEY = "caller-test-key"


class StubAgent:
    def __init__(self):
        self.calls = []
        self.error = None

    def invoke(self, payload):
        decision = research_decision(payload)
        if decision is not None:
            return {"messages": [SimpleNamespace(type="ai", content=decision)]}
        self.calls.append(payload)
        if self.error is not None:
            raise self.error

        return {"messages": [SimpleNamespace(type="ai", content="An answer. [1]")]}


class StubLimiter:
    """Rate limiter stub: mencatat key dan mengembalikan keputusan tetap."""

    def __init__(self, decision: RateLimitDecision):
        self.decision = decision
        self.keys: list[str] = []

    async def check(self, api_key: str) -> RateLimitDecision:
        self.keys.append(api_key)
        return self.decision

    async def aclose(self) -> None:
        pass


class PingLimiter(StubLimiter):
    """Stub limiter dengan status ping Redis yang dapat diatur."""

    def __init__(self, healthy: bool):
        super().__init__(RateLimitDecision.ALLOWED)
        self.healthy = healthy

    async def ping(self) -> bool:
        return self.healthy


class SlowTimeoutAgent:
    """LLM stub yang gagal setelah deadline lewat."""

    def __init__(self):
        self.calls = 0

    def invoke(self, payload):
        self.calls += 1
        time.sleep(0.05)
        raise RuntimeError("provider timeout after work")


@pytest.fixture(autouse=True)
def web_evidence(monkeypatch):
    """Stub batas HTTP/search tanpa jaringan; pipeline grounding tetap dijalankan."""
    monkeypatch.setattr(config, "SEARCH_PROVIDER", "duckduckgo")
    monkeypatch.setattr(config, "SEARCH_FALLBACK_ENABLED", False)
    monkeypatch.setattr(config, "BROWSER_FALLBACK_ENABLED", False)
    monkeypatch.setattr(
        search_module,
        "_search_ddgs",
        lambda query, timeout=None: [
            search_module.SearchResult(
                title="Example article",
                url="https://example.com/article",
                snippet="A short source excerpt.",
            )
        ],
    )
    monkeypatch.setattr(fetch_module, "is_url_blocked", lambda url: (False, ""))
    monkeypatch.setattr(
        fetch_module, "is_url_allowed", lambda url, timeout=None, rate_limiter=None: True
    )
    monkeypatch.setattr(fetch_module, "_rate_limiter", Mock())
    fetcher = Mock(max_retries=1)
    fetcher.fetch.return_value = (
        200,
        "text/html",
        "<title>Example article</title><body>A short source excerpt.</body>",
    )
    monkeypatch.setattr(fetch_module, "_get_http_fetcher", lambda: fetcher)


@pytest.fixture
def api_client(monkeypatch):
    monkeypatch.setattr(config, "API_ALLOWED_KEYS", (API_KEY,))
    # Hermetic: jangan bangun Redis limiter dari .env lokal di unit test.
    monkeypatch.setattr(config, "RATE_LIMIT_REDIS_URL", None)
    agent = StubAgent()
    factory_calls = []

    def agent_factory():
        factory_calls.append(True)
        return agent

    limiter = StubLimiter(RateLimitDecision.ALLOWED)
    with TestClient(
        create_app(agent_factory=agent_factory, rate_limiter=limiter),
        raise_server_exceptions=False,
    ) as client:
        yield client, agent, factory_calls


def test_valid_question_returns_separate_answer_and_citations(api_client):
    client, agent, _ = api_client

    response = client.post(
        "/api/v1/ask",
        headers={"Authorization": f"Bearer {API_KEY}"},
        json={"question": "What is new?"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "answer": "An answer. [1]",
        "citations": [
            {
                "id": 1,
                "title": "Example article",
                "url": "https://example.com/article",
                "snippet": "A short source excerpt.",
            }
        ],
    }
    assert len(agent.calls) == 1
    assert agent.calls[0]["messages"][0] == {"role": "user", "content": "What is new?"}


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer wrong-key"}],
    ids=["missing-key", "invalid-key"],
)
def test_missing_or_invalid_key_rejects_without_running_agent(api_client, headers):
    client, agent, _ = api_client

    response = client.post("/api/v1/ask", headers=headers, json={"question": "Question"})

    assert response.status_code == 401
    assert response.json() == {"error": {"code": "unauthorized", "message": "API key tidak valid."}}
    assert agent.calls == []


@pytest.mark.parametrize("question", ["", " \t\n "])
def test_blank_question_is_422_and_does_not_run_agent(api_client, question):
    client, agent, _ = api_client

    response = client.post(
        "/api/v1/ask",
        headers={"Authorization": f"Bearer {API_KEY}"},
        json={"question": question},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"
    assert agent.calls == []


def test_agent_failure_returns_generic_500_envelope(api_client):
    client, agent, _ = api_client
    agent.error = RuntimeError("private backend detail")

    response = client.post(
        "/api/v1/ask",
        headers={"Authorization": f"Bearer {API_KEY}"},
        json={"question": "Question"},
    )

    assert response.status_code == 500
    assert response.json() == {
        "error": {"code": "internal_error", "message": "Terjadi kesalahan internal."}
    }
    assert "private backend detail" not in response.text
    assert len(agent.calls) == 1
    assert (
        'browsing_agent_requests_total{outcome="error"} 1'
        in client.get("/metrics", headers={"Authorization": f"Bearer {API_KEY}"}).text
    )


def test_error_event_has_request_id_and_class(api_client, monkeypatch):
    client, agent, _ = api_client
    agent.error = RuntimeError("private backend detail")
    events = []
    monkeypatch.setattr(
        "api.oplog.log_event", lambda event, **fields: events.append((event, fields))
    )

    response = client.post(
        "/api/v1/ask",
        headers={"Authorization": f"Bearer {API_KEY}"},
        json={"question": "Question"},
    )

    request_id = response.headers["X-Request-ID"]
    errors = [fields for event, fields in events if event == "api.error"]
    requests = [fields for event, fields in events if event == "api.request"]

    assert errors and errors[0]["error"] == "RuntimeError"
    assert errors[0]["request_id"] == request_id
    assert requests and requests[0]["request_id"] == request_id
    assert "private backend detail" not in str(events)


def _assert_request_id(response):
    request_id = response.headers["X-Request-ID"]
    assert len(request_id) == 12
    assert all(character in "0123456789abcdef" for character in request_id)
    return request_id


def test_request_id_header_on_success_401_422_and_504(api_client):
    client, agent, _ = api_client

    valid = client.post(
        "/api/v1/ask",
        headers={"Authorization": f"Bearer {API_KEY}"},
        json={"question": "Question"},
    )
    missing = client.post("/api/v1/ask", json={"question": "Question"})
    blank = client.post(
        "/api/v1/ask",
        headers={"Authorization": f"Bearer {API_KEY}"},
        json={"question": " "},
    )
    agent.error = AgentTimeoutError("deadline")
    timeout = client.post(
        "/api/v1/ask",
        headers={"Authorization": f"Bearer {API_KEY}"},
        json={"question": "Question"},
    )

    assert [item.status_code for item in (valid, missing, blank, timeout)] == [
        200,
        401,
        422,
        504,
    ]
    ids = {_assert_request_id(item) for item in (valid, missing, blank, timeout)}
    assert len(ids) == 4


def test_client_supplied_request_id_is_ignored(api_client):
    client, _, _ = api_client

    response = client.post(
        "/api/v1/ask",
        headers={
            "Authorization": f"Bearer {API_KEY}",
            "X-Request-ID": "attacker-controlled",
        },
        json={"question": "Question"},
    )

    assert _assert_request_id(response) != "attacker-controlled"


def test_readyz_ping_exception_returns_503(monkeypatch):
    class RaisingPingLimiter(PingLimiter):
        async def ping(self) -> bool:
            raise ConnectionError("redis down")

    monkeypatch.setattr(config, "API_ALLOWED_KEYS", (API_KEY,))
    monkeypatch.setattr(config, "RATE_LIMIT_REDIS_URL", None)

    with TestClient(
        create_app(
            agent_factory=lambda: StubAgent(),
            rate_limiter=RaisingPingLimiter(True),
        )
    ) as client:
        response = client.get("/readyz")

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready", "dependency": "redis"}


def test_agent_timeout_returns_504(api_client):
    client, agent, _ = api_client
    agent.error = AgentTimeoutError("deadline")

    response = client.post(
        "/api/v1/ask",
        headers={"Authorization": f"Bearer {API_KEY}"},
        json={"question": "Question"},
    )

    assert response.status_code == 504
    assert response.json() == {
        "error": {
            "code": "request_timeout",
            "message": "Permintaan melebihi batas waktu.",
        }
    }
    metrics = client.get("/metrics", headers={"Authorization": f"Bearer {API_KEY}"}).text
    assert 'browsing_agent_requests_total{outcome="timeout"} 1' in metrics


def test_expired_agent_deadline_returns_504_without_running_agent(api_client, monkeypatch):
    client, agent, _ = api_client
    monkeypatch.setattr(config, "AGENT_REQUEST_TIMEOUT", 0)

    response = client.post(
        "/api/v1/ask",
        headers={"Authorization": f"Bearer {API_KEY}"},
        json={"question": "Question"},
    )

    assert response.status_code == 504
    assert response.json()["error"]["code"] == "request_timeout"
    assert agent.calls == []


def test_late_llm_failure_returns_504_and_releases_semaphore(monkeypatch):
    monkeypatch.setattr(config, "API_ALLOWED_KEYS", (API_KEY,))
    monkeypatch.setattr(config, "RATE_LIMIT_REDIS_URL", None)
    monkeypatch.setattr(config, "AGENT_REQUEST_TIMEOUT", 0.01)
    monkeypatch.setattr(config, "MAX_CONCURRENT_AGENT_RUNS", 1)
    agent = SlowTimeoutAgent()

    with TestClient(
        create_app(
            agent_factory=lambda: agent,
            rate_limiter=StubLimiter(RateLimitDecision.ALLOWED),
        ),
        raise_server_exceptions=False,
    ) as client:
        response = client.post(
            "/api/v1/ask",
            headers={"Authorization": f"Bearer {API_KEY}"},
            json={"question": "Question"},
        )
        metrics = client.get("/metrics", headers={"Authorization": f"Bearer {API_KEY}"}).text
        semaphore = client.app.state.concurrency_semaphore

        assert response.status_code == 504
        assert response.json()["error"]["code"] == "request_timeout"
        assert 'browsing_agent_requests_total{outcome="timeout"} 1' in metrics
        assert 'outcome="error"' not in metrics
        assert agent.calls == 1
        assert semaphore.acquire(blocking=False)
        semaphore.release()


def test_default_agent_factory_disables_llm_retries(monkeypatch):
    from api import _default_agent_factory

    load = Mock(return_value=object())
    define = Mock(return_value=object())
    monkeypatch.setattr("api.load_llm", load)
    monkeypatch.setattr("api.define_agent", define)

    _default_agent_factory()

    load.assert_called_once_with(max_retries=0)


def test_health_check_is_public_and_does_not_expose_configuration(api_client):
    client, _, _ = api_client

    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert API_KEY not in response.text


def test_readyz_ready_with_limiter_without_ping(api_client):
    client, _, _ = api_client

    response = client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_create_app_requires_rate_limiter(monkeypatch):
    monkeypatch.setattr(config, "RATE_LIMIT_REDIS_URL", None)

    with pytest.raises(RuntimeError, match="RATE_LIMIT_REDIS_URL wajib"):
        with TestClient(create_app(agent_factory=lambda: StubAgent())):
            pass


def test_create_app_rejects_unregistered_search_provider(monkeypatch):
    monkeypatch.setattr(config, "SEARCH_PROVIDER", "missing-provider")

    with pytest.raises(RuntimeError, match="SEARCH_PROVIDER tidak dikenal"):
        with TestClient(
            create_app(
                agent_factory=lambda: StubAgent(),
                rate_limiter=StubLimiter(RateLimitDecision.ALLOWED),
            )
        ):
            pass


@pytest.mark.parametrize("healthy, status", [(True, 200), (False, 503)])
def test_readyz_reflects_redis_ping(monkeypatch, healthy, status):
    monkeypatch.setattr(config, "API_ALLOWED_KEYS", (API_KEY,))
    monkeypatch.setattr(config, "RATE_LIMIT_REDIS_URL", None)
    limiter = PingLimiter(healthy)

    with TestClient(create_app(agent_factory=lambda: StubAgent(), rate_limiter=limiter)) as client:
        response = client.get("/readyz")

    assert response.status_code == status
    if not healthy:
        assert response.json() == {"status": "not_ready", "dependency": "redis"}


def test_agent_is_created_once_and_fetcher_is_cleaned_at_shutdown(monkeypatch):
    # Satu-satunya test yang tidak patch validator startup: lifespan (dan AGENTS.md
    # quality gate) boleh jalan dengan kredensial nyata .env/CI.
    monkeypatch.setattr(config, "RATE_LIMIT_REDIS_URL", None)
    factory = Mock(return_value=StubAgent())
    cleanup = Mock()
    monkeypatch.setattr("api.fetcher_cleanup", cleanup)

    with TestClient(
        create_app(
            agent_factory=factory,
            rate_limiter=StubLimiter(RateLimitDecision.ALLOWED),
        )
    ):
        assert factory.call_count == 1

    assert factory.call_count == 1
    cleanup.assert_called_once_with()


def test_oversized_request_body_returns_413(api_client):
    client, agent, _ = api_client

    response = client.post(
        "/api/v1/ask",
        headers={"Authorization": f"Bearer {API_KEY}"},
        json={"question": "x" * 20000},
    )

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "request_too_large"
    _assert_request_id(response)
    assert agent.calls == []


def test_overlong_question_is_rejected(api_client, monkeypatch):
    client, agent, _ = api_client
    monkeypatch.setattr(config, "MAX_QUESTION_LENGTH", 10)

    response = client.post(
        "/api/v1/ask",
        headers={"Authorization": f"Bearer {API_KEY}"},
        json={"question": "x" * 11},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"
    assert "terlalu panjang" in response.json()["error"]["message"]
    assert agent.calls == []


def test_rate_limit_exceeded_returns_429(monkeypatch):
    monkeypatch.setattr(config, "API_ALLOWED_KEYS", (API_KEY,))
    monkeypatch.setattr(config, "RATE_LIMIT_REDIS_URL", None)
    limiter = StubLimiter(RateLimitDecision.LIMITED)

    with TestClient(create_app(agent_factory=lambda: StubAgent(), rate_limiter=limiter)) as client:
        response = client.post(
            "/api/v1/ask",
            headers={"Authorization": f"Bearer {API_KEY}"},
            json={"question": "Question"},
        )

    assert response.status_code == 429
    assert response.json() == {
        "error": {
            "code": "rate_limited",
            "message": "Terlalu banyak request. Coba lagi dalam satu menit.",
        }
    }
    assert limiter.keys == [API_KEY]
    assert (
        'browsing_agent_requests_total{outcome="rate_limited"} 1'
        in client.get("/metrics", headers={"Authorization": f"Bearer {API_KEY}"}).text
    )


def test_redis_unavailable_returns_503_and_does_not_run_agent(monkeypatch):
    """ADR-0006: limiter tidak terjangkau -> fail-closed 503, bukan diizinkan."""
    monkeypatch.setattr(config, "API_ALLOWED_KEYS", (API_KEY,))
    monkeypatch.setattr(config, "RATE_LIMIT_REDIS_URL", None)
    limiter = StubLimiter(RateLimitDecision.UNAVAILABLE)
    agent = StubAgent()

    with TestClient(create_app(agent_factory=lambda: agent, rate_limiter=limiter)) as client:
        response = client.post(
            "/api/v1/ask",
            headers={"Authorization": f"Bearer {API_KEY}"},
            json={"question": "Question"},
        )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "dependency_unavailable"
    assert agent.calls == []


def test_concurrency_cap_returns_429_when_exhausted(monkeypatch):
    monkeypatch.setattr(config, "API_ALLOWED_KEYS", (API_KEY,))
    monkeypatch.setattr(config, "RATE_LIMIT_REDIS_URL", None)
    monkeypatch.setattr(config, "MAX_CONCURRENT_AGENT_RUNS", 1)

    with TestClient(
        create_app(
            agent_factory=lambda: StubAgent(),
            rate_limiter=StubLimiter(RateLimitDecision.ALLOWED),
        )
    ) as client:
        semaphore = client.app.state.concurrency_semaphore
        assert semaphore.acquire(blocking=False)

        busy = client.post(
            "/api/v1/ask",
            headers={"Authorization": f"Bearer {API_KEY}"},
            json={"question": "Question"},
        )
        semaphore.release()

        ok = client.post(
            "/api/v1/ask",
            headers={"Authorization": f"Bearer {API_KEY}"},
            json={"question": "Question"},
        )

    assert busy.status_code == 429
    assert busy.json()["error"]["code"] == "server_busy"
    assert ok.status_code == 200


def test_metrics_expose_outcome_counters_and_latency(api_client):
    """ADR-0010: /metrics memerlukan auth dan mencerminkan outcome request."""
    client, agent, _ = api_client
    client.post(
        "/api/v1/ask",
        headers={"Authorization": f"Bearer {API_KEY}"},
        json={"question": "What is new?"},
    )
    client.post(
        "/api/v1/ask", headers={"Authorization": "Bearer wrong-key"}, json={"question": "x"}
    )

    response = client.get("/metrics", headers={"Authorization": f"Bearer {API_KEY}"})

    assert response.status_code == 200
    assert 'browsing_agent_requests_total{outcome="ok"} 1' in response.text
    assert 'browsing_agent_requests_total{outcome="unauthorized"} 1' in response.text
    assert "browsing_agent_request_duration_seconds_count 2" in response.text
    assert len(agent.calls) == 1


def test_metrics_requires_auth(api_client):
    client, _, _ = api_client

    missing = client.get("/metrics")
    invalid = client.get("/metrics", headers={"Authorization": "Bearer wrong-key"})

    assert missing.status_code == 401
    assert invalid.status_code == 401
    assert missing.json()["error"]["code"] == "unauthorized"


def test_ask_logs_single_request_event(api_client, monkeypatch):
    """Satu event final per request (durasi/status) menggantikan pasangan ask_ok/ask_rejected."""
    client, _, _ = api_client
    events = []
    monkeypatch.setattr(
        "api.oplog.log_event", lambda event, **fields: events.append((event, fields))
    )

    client.post(
        "/api/v1/ask",
        headers={"Authorization": f"Bearer {API_KEY}"},
        json={"question": "What is new?"},
    )

    final_events = [fields for event, fields in events if event == "api.request"]
    assert len(final_events) == 1
    assert final_events[0]["outcome"] == "ok"
    assert final_events[0]["status"] == 200
    assert "duration_ms" in final_events[0]
