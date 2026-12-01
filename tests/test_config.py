"""Unit test konfigurasi: pembacaan .env strict tanpa default hardcoded (fail-fast)."""

import importlib

import pytest

import config

_REQUIRED_VARS = [
    "LLM_TEMPERATURE",
    "LLM_MAX_TOKENS",
    "LLM_TIMEOUT",
    "LLM_MAX_RETRIES",
    "MAX_TOOL_CALLS",
    "MAX_URLS_PER_QUERY",
    "MAX_SEARCH_RESULTS",
    "SEARCH_CANDIDATE_LIMIT",
    "REQUEST_TIMEOUT",
    "BROWSER_FALLBACK_ENABLED",
    "FETCH_MAX_RETRIES",
    "FETCH_MAX_REDIRECTS",
    "BROWSER_WAIT_TIMEOUT",
    "FETCH_MAX_CONTENT_CHARS",
    "FETCH_MAX_RESPONSE_BYTES",
    "USER_AGENT",
    "RATE_LIMIT_PER_DOMAIN_SECONDS",
    "ROBOTS_FAIL_OPEN",
    "ROBOTS_CACHE_TTL_SECONDS",
    "ROBOTS_CACHE_MAX_ENTRIES",
    "SEARCH_PROVIDER",
    "SEARCH_FALLBACK_ENABLED",
    "MLFLOW_TRACING_ENABLED",
    "RATE_LIMIT_REQUESTS_PER_MINUTE",
    "RATE_LIMIT_REDIS_TIMEOUT",
    "RATE_LIMIT_WINDOW_SECONDS",
    "MAX_CONCURRENT_AGENT_RUNS",
    "MAX_QUESTION_LENGTH",
    "MAX_REQUEST_BYTES",
    "AGENT_REQUEST_TIMEOUT",
    "BROWSER_PAGE_LOAD_TIMEOUT",
    "MODELHUB_USER_AGENT",
    "SEARCH_TRUSTED_DOMAINS",
    "SEARCH_TRUSTED_SCORE",
    "SEARCH_DEFAULT_SCORE",
    "DDG_RETRY_BACKENDS",
    "DDG_RETRY_DELAY_SECONDS",
    "SEARXNG_SAFESEARCH",
    "FETCH_BACKOFF_BASE_SECONDS",
    "BROWSER_JS_HEAVY_MIN_CHARS",
    "FETCH_MAX_HEADINGS",
    "EVIDENCE_HASH_CHARS",
    "EVIDENCE_SNIPPET_CHARS",
    "RATE_LIMIT_KEY_HASH_CHARS",
    "RATE_LIMIT_BUCKET_PREFIX",
    "RATE_LIMIT_BUCKET_TTL_FACTOR",
    "GUARDRAIL_BLOCKED_DOMAINS",
    "GUARDRAIL_BLOCKED_PATH_SEGMENTS",
    "API_ALLOWED_KEYS",
    "UI_API_KEY",
]

_LLM_KEYS = [
    "MODELHUB_API_KEY",
    "MODELHUB_BASE_URL",
    "MODELHUB_MODEL_NAME",
    "AZURE_OPENAI_API_KEY",
    "AZURE_OPENAI_ENDPOINT",
    "AZURE_OPENAI_DEPLOYMENT_NAME",
    "AZURE_OPENAI_PREVIEW_API_VERSION",
]

_MLFLOW_VARS = [
    "MLFLOW_TRACKING_URI",
    "MLFLOW_EXPERIMENT_ID",
    "MLFLOW_HTTP_TIMEOUT",
    "MLFLOW_PREFLIGHT_TIMEOUT",
]


@pytest.fixture(autouse=True)
def _restore_config():
    """Pastikan modul config kembali membaca environment asli setelah tiap test."""
    yield
    importlib.reload(config)


def test_missing_required_vars_fail_fast(monkeypatch):
    # Isolasi dari file .env lokal agar hanya os.environ yang dibaca.
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: None)
    for name in _REQUIRED_VARS + _MLFLOW_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MLFLOW_TRACING_ENABLED", "true")

    with pytest.raises(ValueError, match="LLM_TEMPERATURE"):
        importlib.reload(config)


def test_blank_required_value_treated_as_missing(monkeypatch):
    monkeypatch.setenv("MAX_TOOL_CALLS", "  ")

    with pytest.raises(ValueError, match="MAX_TOOL_CALLS"):
        importlib.reload(config)


def test_mlflow_group_optional_when_tracing_disabled(monkeypatch):
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: None)
    for name in _MLFLOW_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MLFLOW_TRACING_ENABLED", "false")

    reloaded = importlib.reload(config)

    assert reloaded.MLFLOW_TRACING_ENABLED is False
    assert reloaded.MLFLOW_HTTP_TIMEOUT is None
    assert reloaded.MLFLOW_PREFLIGHT_TIMEOUT is None


def test_mlflow_group_required_when_tracing_enabled(monkeypatch):
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: None)
    for name in _MLFLOW_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MLFLOW_TRACING_ENABLED", "true")

    with pytest.raises(ValueError, match="MLFLOW_TRACKING_URI"):
        importlib.reload(config)


def test_values_come_from_env_not_code(monkeypatch):
    monkeypatch.setenv("MAX_TOOL_CALLS", "7")
    monkeypatch.setenv("LLM_TEMPERATURE", "0.123")

    reloaded = importlib.reload(config)

    assert reloaded.MAX_TOOL_CALLS == 7
    assert reloaded.LLM_TEMPERATURE == 0.123


def test_invalid_integer_raises_clear_error(monkeypatch):
    monkeypatch.setenv("MAX_TOOL_CALLS", "abc")

    with pytest.raises(ValueError, match="MAX_TOOL_CALLS"):
        importlib.reload(config)


def test_invalid_float_raises_clear_error(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_DOMAIN_SECONDS", "cepat")

    with pytest.raises(ValueError, match="RATE_LIMIT_PER_DOMAIN_SECONDS"):
        importlib.reload(config)


def test_invalid_bool_raises_clear_error(monkeypatch):
    monkeypatch.setenv("BROWSER_FALLBACK_ENABLED", "mungkin")

    with pytest.raises(ValueError, match="BROWSER_FALLBACK_ENABLED"):
        importlib.reload(config)


def test_bool_accepts_common_truthy_values(monkeypatch):
    monkeypatch.setenv("BROWSER_FALLBACK_ENABLED", "FALSE")

    reloaded = importlib.reload(config)

    assert reloaded.BROWSER_FALLBACK_ENABLED is False


def _isolate_env(monkeypatch):
    """Isolasi .env lokal; hanya os.environ yang dibaca."""
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: None)


def _clear_llm_keys(monkeypatch):
    """Hapus semua kredensial LLM agar validator provider diuji secara eksplisit."""
    for name in _LLM_KEYS:
        monkeypatch.delenv(name, raising=False)


def test_missing_api_allowed_keys_fails_fast(monkeypatch):
    _isolate_env(monkeypatch)
    monkeypatch.delenv("API_ALLOWED_KEYS", raising=False)

    with pytest.raises(ValueError, match="API_ALLOWED_KEYS"):
        importlib.reload(config)


def test_missing_ui_api_key_fails_fast(monkeypatch):
    _isolate_env(monkeypatch)
    monkeypatch.delenv("UI_API_KEY", raising=False)

    with pytest.raises(ValueError, match="UI_API_KEY"):
        importlib.reload(config)


def test_ui_api_key_must_be_allowed(monkeypatch):
    _isolate_env(monkeypatch)
    monkeypatch.setenv("API_ALLOWED_KEYS", _VALID_CALLER_KEY)
    monkeypatch.setenv("UI_API_KEY", _VALID_UI_KEY)

    with pytest.raises(ValueError, match="harus tercantum di API_ALLOWED_KEYS"):
        importlib.reload(config)


def test_nginx_service_key_must_be_allowed(monkeypatch):
    _isolate_env(monkeypatch)
    monkeypatch.setenv("API_ALLOWED_KEYS", f"{_VALID_CALLER_KEY},{_VALID_UI_KEY}")
    monkeypatch.setenv("UI_API_KEY", _VALID_UI_KEY)
    monkeypatch.setenv("UI_TO_API_KEY", _VALID_UI_TO_KEY)

    with pytest.raises(ValueError, match="UI_TO_API_KEY"):
        importlib.reload(config)


def test_nginx_service_key_defaults_to_ui_key(monkeypatch):
    _isolate_env(monkeypatch)
    monkeypatch.setenv("API_ALLOWED_KEYS", f"{_VALID_CALLER_KEY},{_VALID_UI_KEY}")
    monkeypatch.setenv("UI_API_KEY", _VALID_UI_KEY)
    monkeypatch.delenv("UI_TO_API_KEY", raising=False)

    reloaded = importlib.reload(config)

    assert reloaded.UI_TO_API_KEY == _VALID_UI_KEY


def test_allowed_keys_parsed_without_blank_entries(monkeypatch):
    _isolate_env(monkeypatch)
    monkeypatch.setenv("API_ALLOWED_KEYS", f" {_VALID_CALLER_KEY} , ,{_VALID_UI_KEY}, ")
    monkeypatch.setenv("UI_API_KEY", _VALID_UI_KEY)
    monkeypatch.delenv("UI_TO_API_KEY", raising=False)

    reloaded = importlib.reload(config)

    assert reloaded.API_ALLOWED_KEYS == (_VALID_CALLER_KEY, _VALID_UI_KEY)
    assert reloaded.UI_API_KEY == _VALID_UI_KEY


def test_incomplete_modelhub_config_fails_fast(monkeypatch):
    _isolate_env(monkeypatch)
    _clear_llm_keys(monkeypatch)
    monkeypatch.setenv("MODELHUB_API_KEY", _VALID_MODELHUB_KEY)
    monkeypatch.delenv("MODELHUB_BASE_URL", raising=False)

    with pytest.raises(ValueError, match="MODELHUB_BASE_URL dan MODELHUB_MODEL_NAME"):
        importlib.reload(config)


def test_no_llm_provider_fails_fast(monkeypatch):
    _isolate_env(monkeypatch)
    _clear_llm_keys(monkeypatch)

    with pytest.raises(ValueError, match="MODELHUB_API_KEY"):
        importlib.reload(config)


def test_complete_azure_credentials_allow_startup_without_modelhub(monkeypatch):
    _isolate_env(monkeypatch)
    _clear_llm_keys(monkeypatch)
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", _VALID_AZURE_KEY)
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://azure.example/")
    monkeypatch.setenv("AZURE_OPENAI_PREVIEW_API_VERSION", "2024-12-01-preview")

    reloaded = importlib.reload(config)

    assert reloaded.MODELHUB_API_KEY is None
    assert reloaded.AZURE_OPENAI_API_KEY == _VALID_AZURE_KEY


def test_unknown_search_provider_is_validated_at_startup_runtime(monkeypatch):
    monkeypatch.setenv("SEARCH_PROVIDER", "google")

    reloaded = importlib.reload(config)

    assert reloaded.SEARCH_PROVIDER == "google"


def test_tuning_values_are_parsed_from_env(monkeypatch):
    monkeypatch.setenv("SEARCH_TRUSTED_DOMAINS", ".edu, .gov")
    monkeypatch.setenv("DDG_RETRY_BACKENDS", "lite,auto")
    monkeypatch.setenv("GUARDRAIL_BLOCKED_DOMAINS", "satu.example,dua.example")
    monkeypatch.setenv("SEARXNG_SAFESEARCH", "2")
    monkeypatch.setenv("SEARCH_TRUSTED_SCORE", "42")

    reloaded = importlib.reload(config)

    assert reloaded.SEARCH_TRUSTED_DOMAINS == (".edu", ".gov")
    assert reloaded.DDG_RETRY_BACKENDS == ("lite", "auto")
    assert reloaded.GUARDRAIL_BLOCKED_DOMAINS == ("satu.example", "dua.example")
    assert reloaded.SEARXNG_SAFESEARCH == 2
    assert reloaded.SEARCH_TRUSTED_SCORE == 42


def test_invalid_searxng_safesearch_fails_fast(monkeypatch):
    monkeypatch.setenv("SEARXNG_SAFESEARCH", "3")

    with pytest.raises(ValueError, match="SEARXNG_SAFESEARCH"):
        importlib.reload(config)


def test_empty_blocked_domains_fails_fast(monkeypatch):
    monkeypatch.setenv("GUARDRAIL_BLOCKED_DOMAINS", " , ")

    with pytest.raises(ValueError, match="GUARDRAIL_BLOCKED_DOMAINS"):
        importlib.reload(config)


def test_optional_browser_paths_are_read_from_env(monkeypatch):
    monkeypatch.setenv("CHROME_BIN", "/opt/chromium")
    monkeypatch.setenv("CHROMEDRIVER_PATH", "/opt/chromedriver")

    reloaded = importlib.reload(config)

    assert reloaded.CHROME_BIN == "/opt/chromium"
    assert reloaded.CHROMEDRIVER_PATH == "/opt/chromedriver"


_VALID_CALLER_KEY = "caller-0123456789abcdef0123456789abcdef"
_VALID_UI_KEY = "ui-0123456789abcdef0123456789abcdef"
_VALID_UI_TO_KEY = "ui-to-0123456789abcdef0123456789abcdef"
_VALID_MODELHUB_KEY = "modelhub-0123456789abcdef0123456789abcdef"
_VALID_AZURE_KEY = "azure-0123456789abcdef0123456789abcdef"
_VALID_SEARXNG_SECRET = "searxng-0123456789abcdef0123456789abcdef"


def _set_valid_api_keys(monkeypatch):
    monkeypatch.setenv(
        "API_ALLOWED_KEYS",
        f"{_VALID_CALLER_KEY},{_VALID_UI_KEY},{_VALID_UI_TO_KEY}",
    )
    monkeypatch.setenv("UI_API_KEY", _VALID_UI_KEY)
    monkeypatch.setenv("UI_TO_API_KEY", _VALID_UI_TO_KEY)


def test_placeholder_api_key_rejected(monkeypatch):
    _isolate_env(monkeypatch)
    monkeypatch.setenv("API_ALLOWED_KEYS", "replace-with-caller-key")
    monkeypatch.setenv("UI_API_KEY", "replace-with-ui-key")

    with pytest.raises(ValueError, match="placeholder"):
        importlib.reload(config)


def test_placeholder_ui_key_rejected(monkeypatch):
    _isolate_env(monkeypatch)
    _set_valid_api_keys(monkeypatch)
    monkeypatch.setenv("UI_API_KEY", "replace-with-ui-key")

    with pytest.raises(ValueError, match="UI_API_KEY.*placeholder"):
        importlib.reload(config)


def test_placeholder_modelhub_key_rejected(monkeypatch):
    _isolate_env(monkeypatch)
    _clear_llm_keys(monkeypatch)
    _set_valid_api_keys(monkeypatch)
    monkeypatch.setenv("MODELHUB_API_KEY", "your-modelhub-api-key-here")
    monkeypatch.setenv("MODELHUB_BASE_URL", "https://modelhub.example/v1")
    monkeypatch.setenv("MODELHUB_MODEL_NAME", "your-model-name")

    with pytest.raises(ValueError, match="MODELHUB_API_KEY.*placeholder"):
        importlib.reload(config)


def test_placeholder_searxng_secret_rejected(monkeypatch):
    _isolate_env(monkeypatch)
    _clear_llm_keys(monkeypatch)
    _set_valid_api_keys(monkeypatch)
    monkeypatch.setenv("MODELHUB_API_KEY", _VALID_MODELHUB_KEY)
    monkeypatch.setenv("MODELHUB_BASE_URL", "https://modelhub.example/v1")
    monkeypatch.setenv("MODELHUB_MODEL_NAME", "model")
    monkeypatch.setenv("SEARXNG_SECRET", "replace-with-random-searxng-secret")

    with pytest.raises(ValueError, match="SEARXNG_SECRET.*placeholder"):
        importlib.reload(config)


def test_short_secret_rejected(monkeypatch):
    _isolate_env(monkeypatch)
    monkeypatch.setenv("API_ALLOWED_KEYS", "short-key")
    monkeypatch.setenv("UI_API_KEY", "short-key")

    with pytest.raises(ValueError, match="terlalu pendek"):
        importlib.reload(config)


def test_low_entropy_secret_rejected(monkeypatch):
    _isolate_env(monkeypatch)
    monkeypatch.setenv("API_ALLOWED_KEYS", "a" * 32)
    monkeypatch.setenv("UI_API_KEY", "a" * 32)

    with pytest.raises(ValueError, match="tidak cukup acak"):
        importlib.reload(config)


def test_secret_error_does_not_echo_value(monkeypatch):
    _isolate_env(monkeypatch)
    placeholder = "replace-with-caller-key"
    monkeypatch.setenv("API_ALLOWED_KEYS", placeholder)
    monkeypatch.setenv("UI_API_KEY", placeholder)

    with pytest.raises(ValueError) as excinfo:
        importlib.reload(config)

    assert placeholder not in str(excinfo.value)


def test_valid_long_secrets_accepted(monkeypatch):
    _isolate_env(monkeypatch)
    _clear_llm_keys(monkeypatch)
    _set_valid_api_keys(monkeypatch)
    monkeypatch.setenv("MODELHUB_API_KEY", _VALID_MODELHUB_KEY)
    monkeypatch.setenv("MODELHUB_BASE_URL", "https://modelhub.example/v1")
    monkeypatch.setenv("MODELHUB_MODEL_NAME", "model")
    monkeypatch.setenv("SEARXNG_SECRET", _VALID_SEARXNG_SECRET)

    reloaded = importlib.reload(config)

    assert reloaded.API_ALLOWED_KEYS[0] == _VALID_CALLER_KEY
    assert reloaded.SEARXNG_SECRET == _VALID_SEARXNG_SECRET


def test_short_modelhub_key_accepted(monkeypatch):
    """Panjang kredensial provider ditentukan provider, bukan aplikasi."""
    _isolate_env(monkeypatch)
    _clear_llm_keys(monkeypatch)
    _set_valid_api_keys(monkeypatch)
    modelhub_key = "test-modelhub-key-abc123"
    monkeypatch.setenv("MODELHUB_API_KEY", modelhub_key)
    monkeypatch.setenv("MODELHUB_BASE_URL", "https://modelhub.example/v1")
    monkeypatch.setenv("MODELHUB_MODEL_NAME", "model")

    reloaded = importlib.reload(config)

    assert reloaded.MODELHUB_API_KEY == modelhub_key


def test_short_azure_key_accepted(monkeypatch):
    _isolate_env(monkeypatch)
    _clear_llm_keys(monkeypatch)
    _set_valid_api_keys(monkeypatch)
    azure_key = "azure-key-0123456789"
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", azure_key)
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://azure.example/")
    monkeypatch.setenv("AZURE_OPENAI_PREVIEW_API_VERSION", "2024-12-01-preview")

    reloaded = importlib.reload(config)

    assert reloaded.AZURE_OPENAI_API_KEY == azure_key


def test_fetch_max_redirects_parsed(monkeypatch):
    monkeypatch.setenv("FETCH_MAX_REDIRECTS", "7")

    reloaded = importlib.reload(config)

    assert reloaded.FETCH_MAX_REDIRECTS == 7


def test_ui_key_rejects_unsafe_nginx_characters(monkeypatch):
    _isolate_env(monkeypatch)
    _set_valid_api_keys(monkeypatch)
    unsafe = "ui-key-" + "a1b2c3d4" * 4 + ";"
    monkeypatch.setenv("UI_API_KEY", unsafe)
    monkeypatch.setenv("UI_TO_API_KEY", unsafe)

    with pytest.raises(ValueError, match="tidak aman"):
        importlib.reload(config)


def test_ui_to_key_rejects_unsafe_nginx_characters(monkeypatch):
    _isolate_env(monkeypatch)
    _set_valid_api_keys(monkeypatch)
    monkeypatch.setenv("UI_TO_API_KEY", "ui-to-" + "a1b2c3d4" * 4 + "$")

    with pytest.raises(ValueError, match="tidak aman"):
        importlib.reload(config)


def test_ui_key_accepts_base64_characters(monkeypatch):
    _isolate_env(monkeypatch)
    base64_key = "ui-key-" + "a1b2c3d4" * 3 + "+/="
    monkeypatch.setenv("API_ALLOWED_KEYS", f"{_VALID_CALLER_KEY},{base64_key}")
    monkeypatch.setenv("UI_API_KEY", base64_key)
    monkeypatch.delenv("UI_TO_API_KEY", raising=False)

    reloaded = importlib.reload(config)

    assert reloaded.UI_API_KEY == base64_key


def test_timeout_values_parsed(monkeypatch):
    monkeypatch.setenv("AGENT_REQUEST_TIMEOUT", "120")
    monkeypatch.setenv("BROWSER_PAGE_LOAD_TIMEOUT", "30")

    reloaded = importlib.reload(config)

    assert reloaded.AGENT_REQUEST_TIMEOUT == 120
    assert reloaded.BROWSER_PAGE_LOAD_TIMEOUT == 30


@pytest.mark.parametrize("name", ["AGENT_REQUEST_TIMEOUT", "BROWSER_PAGE_LOAD_TIMEOUT"])
def test_nonpositive_timeout_rejected(monkeypatch, name):
    monkeypatch.setenv(name, "0")

    with pytest.raises(ValueError, match=name):
        importlib.reload(config)


@pytest.mark.parametrize("name", ["FETCH_MAX_RESPONSE_BYTES", "MAX_REQUEST_BYTES"])
def test_nonpositive_size_limit_rejected(monkeypatch, name):
    monkeypatch.setenv(name, "0")

    with pytest.raises(ValueError, match=name):
        importlib.reload(config)


def test_searxng_provider_requires_base_url(monkeypatch):
    monkeypatch.setenv("SEARCH_PROVIDER", "searxng")
    monkeypatch.setenv("SEARXNG_BASE_URL", "")

    with pytest.raises(ValueError, match="SEARXNG_BASE_URL wajib"):
        importlib.reload(config)


def test_searxng_provider_rejects_invalid_base_url(monkeypatch):
    monkeypatch.setenv("SEARCH_PROVIDER", "searxng")
    monkeypatch.setenv("SEARXNG_BASE_URL", "ftp://searxng:8080")

    with pytest.raises(ValueError, match="URL http"):
        importlib.reload(config)
