"""Tests for ``reflex_chatbot.state``: no server, no network."""

from __future__ import annotations

import asyncio
import dataclasses
from collections.abc import AsyncIterator
from typing import Any

import pytest

from reflex_chatbot import state
from reflex_chatbot.settings import Provider

ALPHA = Provider(
    key="alpha",
    label="Alpha AI",
    base_url="http://alpha.invalid/v1",
    api_key="",
    default_model="llama3",
    help="Start the Alpha server.",
)
BETA = Provider(key="beta", label="Beta AI", base_url="http://beta.invalid/v1", api_key="")
PROVIDERS = {"alpha": ALPHA, "beta": BETA}


@pytest.fixture(autouse=True)
def fake_providers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(state, "get_provider", PROVIDERS.__getitem__)


def make_state(**values: Any) -> state.ChatState:
    chat = state.ChatState(_reflex_internal_init=True)
    values.setdefault("provider", "alpha")
    values.setdefault("providers", [{"key": k, "label": p.label} for k, p in PROVIDERS.items()])
    for name, value in values.items():
        setattr(chat, name, value)
    return chat


def call(chat: state.ChatState, name: str, *args: Any) -> Any:
    """Run the function behind an event handler directly."""
    return state.ChatState.event_handlers[name].fn(chat, *args)


def fake_list_models(
    monkeypatch: pytest.MonkeyPatch, models: list[str], error: str = ""
) -> list[Provider]:
    asked: list[Provider] = []

    async def list_models(provider: Provider) -> tuple[list[str], str]:
        asked.append(provider)
        return list(models), error

    monkeypatch.setattr(state.llm, "list_models", list_models)
    return asked


def refresh(chat: state.ChatState) -> list[str]:
    """Drain ``refresh_models``; return the connection value seen at each yield."""

    async def run() -> list[str]:
        return [chat.connection async for _ in call(chat, "refresh_models")]

    return asyncio.run(run())


def fake_stream(
    monkeypatch: pytest.MonkeyPatch, chunks: list[Any]
) -> list[tuple[tuple[Any, ...], dict[str, Any]]]:
    calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    async def stream_chat(*args: Any, **kwargs: Any) -> AsyncIterator[Any]:
        calls.append((args, kwargs))
        for chunk in chunks:
            yield chunk

    monkeypatch.setattr(state.llm, "stream_chat", stream_chat)
    return calls


def respond(chat: state.ChatState, history: list[dict[str, Any]]) -> list[Any]:
    async def run() -> list[Any]:
        return [chunk async for chunk in chat._respond(history)]

    return asyncio.run(run())


def test_provider_options_follow_enabled_order(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = dataclasses.replace(
        state.settings, providers=PROVIDERS, enabled_providers=("beta", "alpha")
    )
    monkeypatch.setattr(state, "settings", fake)

    assert state._provider_options() == [
        {"key": "beta", "label": "Beta AI"},
        {"key": "alpha", "label": "Alpha AI"},
    ]


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        ("llama3", "llama3", True),
        ("llama3", "llama3:latest", True),
        ("llama3:latest", "llama3", True),
        ("llama3:8b", "llama3:70b", False),
        ("llama3", "llama3:8b", False),
        ("llama3:latest", "llama3:8b", False),
    ],
)
def test_same_model(a: str, b: str, same: bool) -> None:
    assert state._same_model(a, b) is same


@pytest.mark.parametrize(
    ("preferred", "models", "expected"),
    [
        ("llama3", ["llama3:latest", "llama3"], "llama3"),
        ("llama3", ["other", "llama3:latest"], "llama3:latest"),
        ("llama3:latest", ["other", "llama3"], "llama3"),
        ("missing", ["first", "second"], "first"),
        ("", ["first", "second"], "first"),
        ("llama3", [], "llama3"),
        ("", [], ""),
    ],
)
def test_pick_default(preferred: str, models: list[str], expected: str) -> None:
    assert state._pick_default(preferred, models) == expected


@pytest.mark.parametrize(("error", "connection"), [("", "ready"), ("boom", "offline")])
def test_refresh_models_connection(
    monkeypatch: pytest.MonkeyPatch, error: str, connection: str
) -> None:
    asked = fake_list_models(monkeypatch, [], error)
    chat = make_state(connection="ready", connection_error="stale")

    assert refresh(chat) == ["checking"]
    assert asked == [ALPHA]
    assert chat.connection == connection
    assert chat.connection_error == error
    # The configured default is offered even when discovery returns nothing.
    assert chat.models == ["llama3"]
    assert chat.model == "llama3"


@pytest.mark.parametrize(
    ("found", "models", "selected"),
    [
        (["a", "b"], ["llama3", "a", "b"], "llama3"),
        (["a", "llama3"], ["a", "llama3"], "llama3"),
        (["a", "llama3:latest"], ["a", "llama3:latest"], "llama3:latest"),
    ],
)
def test_refresh_models_offers_default_once(
    monkeypatch: pytest.MonkeyPatch, found: list[str], models: list[str], selected: str
) -> None:
    fake_list_models(monkeypatch, found)
    chat = make_state()

    refresh(chat)

    assert chat.models == models
    assert chat.model == selected


@pytest.mark.parametrize(("current", "expected"), [("b", "b"), ("gone", "llama3")])
def test_refresh_models_selection(
    monkeypatch: pytest.MonkeyPatch, current: str, expected: str
) -> None:
    fake_list_models(monkeypatch, ["a", "b", "llama3"])
    chat = make_state(model=current)

    refresh(chat)

    assert chat.model == expected


def test_refresh_models_without_default(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_list_models(monkeypatch, ["a", "b"])
    chat = make_state(provider="beta", model="gone")

    refresh(chat)

    assert chat.models == ["a", "b"]
    assert chat.model == "a"


@pytest.mark.parametrize("label", ["Unknown", "Alpha AI"])
def test_set_provider_label_ignored(label: str) -> None:
    chat = make_state(model="m", models=["m"])

    assert asyncio.run(call(chat, "set_provider_label", label)) is None
    assert (chat.provider, chat.model, chat.models) == ("alpha", "m", ["m"])


def test_set_provider_label_changes_provider() -> None:
    chat = make_state(model="m", models=["m"])

    event = asyncio.run(call(chat, "set_provider_label", "Beta AI"))

    assert event == state.ChatState.refresh_models
    assert (chat.provider, chat.model, chat.models) == ("beta", "", [])


@pytest.mark.parametrize(
    ("handler", "argument", "attribute", "expected"),
    [
        ("set_temperature", [70], "temperature", 0.7),
        ("toggle_tools", True, "enable_tools", True),
        ("toggle_tools", False, "enable_tools", False),
        ("toggle_reasoning", True, "show_reasoning", True),
        ("toggle_reasoning", False, "show_reasoning", False),
        ("set_model", "qwen", "model", "qwen"),
    ],
)
def test_setters(handler: str, argument: Any, attribute: str, expected: Any) -> None:
    chat = make_state(models=["llama3", "qwen"])
    if isinstance(expected, bool):
        setattr(chat, attribute, not expected)

    call(chat, handler, argument)

    assert getattr(chat, attribute) == expected


@pytest.mark.parametrize("model", ["unauthorized-model", "", None, 123])
def test_set_model_rejects_unlisted_models(model: Any) -> None:
    chat = make_state(models=["llama3", "qwen"], model="llama3")

    call(chat, "set_model", model)

    assert chat.model == "llama3"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ([-50], 0.0),
        ([0], 0.0),
        ([150], 1.5),
        ([9999], 1.5),
    ],
)
def test_set_temperature_clamps_bounds(raw: list[Any], expected: float) -> None:
    chat = make_state(temperature=0.7)

    call(chat, "set_temperature", raw)

    assert chat.temperature == expected


@pytest.mark.parametrize("raw", [[], [float("nan")], [float("inf")], ["bad"]])
def test_set_temperature_ignores_invalid_values(raw: list[Any]) -> None:
    chat = make_state(temperature=0.7)

    call(chat, "set_temperature", raw)

    assert chat.temperature == 0.7


def test_base_url_redacts_embedded_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    secret_provider = Provider(
        key="secret",
        label="Secret AI",
        base_url="https://alice:topsecret@api.example.invalid/v1",
        api_key="",
    )
    monkeypatch.setattr(state, "get_provider", lambda _: secret_provider)
    chat = make_state(provider="secret")

    assert chat.base_url == "https://api.example.invalid/v1"
    assert "topsecret" not in chat.base_url


def test_new_conversation_resets_chat() -> None:
    chat = make_state(
        messages=[{"id": "1", "role": "user", "content": []}],
        head_id="1",
        last_error="boom",
        is_running=True,
        _cancel_requested=True,
    )

    call(chat, "new_conversation")

    assert chat.messages == []
    assert chat.head_id == ""
    assert chat.last_error == ""
    assert chat.is_running is False
    assert chat._cancel_requested is False


@pytest.mark.parametrize(
    ("connection", "model", "label", "color"),
    [
        ("checking", "", "Conectando con Alpha AI…", "gray"),
        ("ready", "qwen", "Alpha AI · qwen", "green"),
        ("ready", "", "Alpha AI · sin modelo", "green"),
        ("offline", "qwen", "Alpha AI sin conexión", "red"),
    ],
)
def test_status(connection: str, model: str, label: str, color: str) -> None:
    chat = make_state(connection=connection, model=model)

    assert chat.status_label == label
    assert chat.status_color == color


def test_respond_without_model(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_stream(monkeypatch, ["unused"])
    chat = make_state(model="", connection_error="connection refused")

    chunks = respond(chat, [])

    assert len(chunks) == 1
    for text in ("Alpha AI", "connection refused", "Start the Alpha server."):
        assert text in chunks[0]
    assert calls == []


def test_respond_passes_request(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_stream(monkeypatch, [])
    monkeypatch.setattr(
        state, "settings", dataclasses.replace(state.settings, reasoning_effort="high")
    )
    chat = make_state(model="qwen", temperature=0.3, enable_tools=False)
    history = [{"role": "user", "content": "hi"}]

    respond(chat, history)

    [(args, kwargs)] = calls
    assert args == (ALPHA, "qwen", history)
    is_cancelled = kwargs.pop("is_cancelled")
    assert kwargs == {"temperature": 0.3, "use_tools": False, "reasoning_effort": "high"}
    assert is_cancelled() is False
    chat._cancel_requested = True
    assert is_cancelled() is True


@pytest.mark.parametrize("show_reasoning", [True, False])
def test_respond_chunks(monkeypatch: pytest.MonkeyPatch, show_reasoning: bool) -> None:
    reasoning = {"reasoning": "hmm"}
    others = ["one", {"text": "two"}, {"tool_call": {"tool_call_id": "t"}}, "reasoning"]
    chunks = [others[0], reasoning, *others[1:]]
    fake_stream(monkeypatch, chunks)
    chat = make_state(model="qwen", show_reasoning=show_reasoning)

    assert respond(chat, []) == (chunks if show_reasoning else others)


def test_respond_passes_error_text_through(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_stream(monkeypatch, ["> **Error:** connection lost"])
    chat = make_state(model="qwen", show_reasoning=False)

    assert respond(chat, []) == ["> **Error:** connection lost"]
