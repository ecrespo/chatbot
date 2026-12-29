import pytest

from reflex_chatbot.settings import PROVIDER_PRESETS, Provider, Settings, redact_url


def test_defaults(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.delenv("LLM_ENABLED_PROVIDERS", raising=False)
    s = Settings.from_env()
    assert s.default_provider == "ollama"
    assert set(s.enabled_providers) == set(PROVIDER_PRESETS)


def test_provider_overrides(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "custom")
    monkeypatch.setenv("LLM_ENABLED_PROVIDERS", "ollama")
    monkeypatch.setenv("CUSTOM_BASE_URL", "http://vllm:8000/v1/")
    monkeypatch.setenv("CUSTOM_MODELS", "a, b")
    s = Settings.from_env()
    assert s.enabled_providers == ("custom", "ollama")
    custom = s.providers["custom"]
    assert custom.base_url == "http://vllm:8000/v1"
    assert custom.models == ("a", "b")


def test_unknown_provider(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "nope")
    with pytest.raises(ValueError):
        Settings.from_env()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("http://user:secret@host:8000/v1", "http://host:8000/v1"),
        ("https://token@api.example.com/v1", "https://api.example.com/v1"),
        ("http://user:pass@[::1]:8000/v1", "http://[::1]:8000/v1"),
        ("http://localhost:11434/v1", "http://localhost:11434/v1"),
        ("", ""),
    ],
)
def test_redact_url(raw: str, expected: str):
    assert redact_url(raw) == expected
    provider = Provider(key="x", label="X", base_url=raw, api_key="")
    assert provider.display_url == expected


def test_numeric_env_validation(monkeypatch):
    monkeypatch.setenv("LLM_TEMPERATURE", "nan")
    monkeypatch.setenv("LLM_MAX_TOKENS", "-10")
    monkeypatch.setenv("LLM_MAX_TOOL_ROUNDS", "0")
    monkeypatch.setenv("LLM_REQUEST_TIMEOUT", "-5")
    monkeypatch.setenv("CHAT_STREAM_INTERVAL", "inf")
    s = Settings.from_env()
    assert s.temperature == 0.7
    assert s.max_tokens is None
    assert s.max_tool_rounds == 4
    assert s.request_timeout == 120.0
    assert s.stream_interval == 0.05


def test_zero_temperature_and_stream_interval_preserved(monkeypatch):
    monkeypatch.setenv("LLM_TEMPERATURE", "0")
    monkeypatch.setenv("CHAT_STREAM_INTERVAL", "0")
    s = Settings.from_env()
    assert s.temperature == 0.0
    assert s.stream_interval == 0.0


def test_temperature_clamped_from_env(monkeypatch):
    monkeypatch.setenv("LLM_TEMPERATURE", "9.5")
    assert Settings.from_env().temperature == 2.0
    monkeypatch.setenv("LLM_TEMPERATURE", "-1.0")
    assert Settings.from_env().temperature == 0.0
