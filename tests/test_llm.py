"""Tests for the streaming chat loop, with a fake OpenAI client (no network)."""

from __future__ import annotations

import asyncio
import copy
import dataclasses
import json
from types import SimpleNamespace

import openai
import pytest

from reflex_chatbot import llm
from reflex_chatbot.settings import Provider

PROVIDER = Provider(
    key="fake",
    label="Fake LLM",
    base_url="http://fake.invalid/v1",
    api_key="",
    help="Arranca el servidor falso.",
)
SCHEMAS = [{"type": "function", "function": {"name": "echo", "parameters": {}}}]
TOO_MANY = "\n\n> Se detuvo tras demasiadas rondas de herramientas."


@pytest.fixture(autouse=True)
def _clean_caches():
    caches = (llm._clients, llm._NO_TOOLS, llm._NO_REASONING_EFFORT)
    for cache in caches:
        cache.clear()
    yield
    for cache in caches:
        cache.clear()


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setattr(llm, "TOOL_SCHEMAS", SCHEMAS)
    _configure(monkeypatch)


def _configure(monkeypatch, **changes):
    values = {"max_tool_rounds": 4, "max_tokens": None, **changes}
    monkeypatch.setattr(llm, "settings", dataclasses.replace(llm.settings, **values))


# --------------------------------------------------------------------- #
# Fakes
# --------------------------------------------------------------------- #


def _delta(content=None, tool_calls=None, **extra):
    delta = SimpleNamespace(content=content, tool_calls=tool_calls, **extra)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta)])


def _call(index=0, id=None, name=None, arguments=None):
    function = SimpleNamespace(name=name, arguments=arguments)
    return SimpleNamespace(index=index, id=id, function=function)


def _tool_turn(arguments="{}", id=None, name="echo"):
    return [_delta(tool_calls=[_call(id=id, name=name, arguments=arguments)])]


class _Stream:
    def __init__(self, items):
        self._items = items

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False

    async def __aiter__(self):
        for item in self._items:
            if isinstance(item, BaseException):
                raise item
            yield item


class _FakeClient:
    """Each turn is a list of chunks, or an exception raised by ``create``."""

    def __init__(self, turns):
        self.turns = list(turns)
        self.requests = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **request):
        self.requests.append(copy.deepcopy(request))
        assert self.turns, "unexpected extra request"
        turn = self.turns.pop(0)
        if isinstance(turn, BaseException):
            raise turn
        return _Stream(turn)


def _run(monkeypatch, *turns, **kwargs):
    client = _FakeClient(turns)
    monkeypatch.setattr(llm, "_client", lambda provider: client)

    async def collect():
        messages = [{"role": "user", "content": "hola"}]
        stream = llm.stream_chat(PROVIDER, "model-x", messages, **kwargs)
        return [chunk async for chunk in stream]

    return asyncio.run(collect()), client


def _fake_tool(monkeypatch, result=None):
    seen = []

    async def run_tool(name, args):
        seen.append((name, args))
        return {"ok": True} if result is None else result

    monkeypatch.setattr(llm, "run_tool", run_tool)
    return seen


def _status_error(status, body, cls=openai.APIStatusError, message="request failed"):
    def read_json():
        if isinstance(body, Exception):
            raise body
        return body

    response = SimpleNamespace(
        status_code=status,
        headers={},
        request=SimpleNamespace(headers={}),
        history=[],
        next_request=None,
        json=read_json,
    )
    return cls(message, response=response, body=None)


def _text(chunks):
    return "".join(chunk for chunk in chunks if isinstance(chunk, str))


def _tool_chunks(chunks):
    return [c["tool_call"] for c in chunks if isinstance(c, dict) and "tool_call" in c]


# --------------------------------------------------------------------- #
# Text and reasoning
# --------------------------------------------------------------------- #


def test_plain_text_is_streamed_delta_by_delta(monkeypatch):
    turn = [
        SimpleNamespace(choices=[]),  # usage-only chunk
        _delta("Hola, "),
        SimpleNamespace(choices=[SimpleNamespace(delta=None)]),
        _delta("mundo"),
    ]

    chunks, client = _run(monkeypatch, turn, temperature=0.2, use_tools=False)

    assert chunks == ["Hola, ", "mundo"]
    assert client.requests == [
        {
            "model": "model-x",
            "messages": [{"role": "user", "content": "hola"}],
            "stream": True,
            "temperature": 0.2,
        }
    ]


@pytest.mark.parametrize(
    "extra",
    [
        {"reasoning_content": "hmm"},
        {"reasoning": "hmm"},
        {"thinking": "hmm"},
        {"model_extra": {"reasoning": "hmm"}},
    ],
)
def test_reasoning_deltas_come_before_the_text(monkeypatch, extra):
    chunks, _ = _run(monkeypatch, [_delta(**extra), _delta("ok")])

    assert chunks == [{"reasoning": "hmm"}, "ok"]


def test_think_tags_split_across_stream_chunks(monkeypatch):
    pieces = ["a<th", "ink>pla", "n</thi", "nk>b"]

    chunks, _ = _run(monkeypatch, [_delta(piece) for piece in pieces])

    assert _text(chunks) == "ab"
    assert "".join(c["reasoning"] for c in chunks if isinstance(c, dict)) == "plan"


def _split(pieces):
    splitter = llm.ThinkTagSplitter()
    out = [item for piece in pieces for item in splitter.feed(piece)]
    out += splitter.flush()
    merged: dict[str, str] = {"text": "", "reasoning": ""}
    for kind, piece in out:
        assert piece, "empty pieces must not be emitted"
        merged[kind] += piece
    return merged


def test_splitter_is_independent_of_chunk_boundaries():
    source = "uno <think>dos</think> tres <b> </thinking>"
    expected = {"text": "uno  tres <b> </thinking>", "reasoning": "dos"}

    for cut in range(len(source) + 1):
        assert _split([source[:cut], source[cut:]]) == expected, cut
    assert _split(list(source)) == expected


@pytest.mark.parametrize(
    ("pieces", "expected"),
    [
        (["a<think>never closed"], {"text": "a", "reasoning": "never closed"}),
        (["<think>abc</th"], {"text": "", "reasoning": "abc</th"}),
        (["a <thi"], {"text": "a <thi", "reasoning": ""}),
    ],
)
def test_splitter_keeps_everything_on_unclosed_or_partial_tags(pieces, expected):
    assert _split(pieces) == expected


def test_unclosed_think_tag_is_flushed_at_end_of_stream(monkeypatch):
    chunks, _ = _run(monkeypatch, [_delta("<think>half</th")])

    assert chunks == [{"reasoning": "half"}, {"reasoning": "</th"}]


# --------------------------------------------------------------------- #
# Tool calls
# --------------------------------------------------------------------- #


def test_fragmented_tool_call_is_assembled_and_answered(monkeypatch):
    seen = _fake_tool(monkeypatch, {"value": "señal"})
    turn = [
        _delta(tool_calls=[_call(id="abc", name="ec", arguments="")]),
        _delta(tool_calls=[_call(name="ho", arguments='{"te')]),
        _delta(tool_calls=[_call(arguments='xt": "h')]),
        _delta(tool_calls=[_call(arguments='i"}')]),
    ]

    chunks, client = _run(monkeypatch, turn, [_delta("done")])

    assert seen == [("echo", {"text": "hi"})]
    started, finished = _tool_chunks(chunks)
    assert started["tool_call_id"] == finished["tool_call_id"] == "abc"
    assert started["args"] == {"text": "hi"}
    assert "result" not in started
    assert finished["result"] == {"value": "señal"}
    assert finished["is_error"] is False
    assert chunks[-1] == "done"
    assert client.requests[0]["tools"] == SCHEMAS
    assistant, tool = client.requests[1]["messages"][1:]
    assert assistant == {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "abc",
                "type": "function",
                "function": {"name": "echo", "arguments": '{"text": "hi"}'},
            }
        ],
    }
    assert tool == {"role": "tool", "tool_call_id": "abc", "content": '{"value": "señal"}'}


def test_parallel_calls_with_interleaved_fragments_run_in_index_order(monkeypatch):
    seen = _fake_tool(monkeypatch)
    turn = [
        _delta(tool_calls=[_call(index=1, id="b", name="second", arguments='{"n":')]),
        _delta(tool_calls=[_call(index=0, id="a", name="first", arguments='{"n":')]),
        _delta(tool_calls=[_call(index=1, arguments="2}"), _call(index=0, arguments="1}")]),
    ]

    _run(monkeypatch, turn, [_delta("done")])

    assert seen == [("first", {"n": 1}), ("second", {"n": 2})]


@pytest.mark.parametrize(
    "arguments",
    ['{"text": ', "not json", "", "[" * 100_000, '{"a":' * 100_000 + "1" + "}" * 100_000],
    ids=["truncated", "garbage", "empty", "deep-unclosed", "deep-object"],
)
def test_bad_or_hostile_arguments_do_not_crash(monkeypatch, arguments):
    seen = _fake_tool(monkeypatch)

    chunks, client = _run(monkeypatch, _tool_turn(arguments), [_delta("done")])

    assert chunks[-1] == "done"
    assert len(client.requests) == 2
    assert len(seen) == 1
    # The deep object may parse on interpreters with a large recursion budget.
    if not arguments.endswith("}" * 100):
        assert seen == [("echo", {})]


def test_non_object_arguments_are_wrapped(monkeypatch):
    seen = _fake_tool(monkeypatch)

    _run(monkeypatch, _tool_turn("[1, 2]"), [_delta("done")])

    assert seen == [("echo", {"value": [1, 2]})]


def test_error_result_is_flagged(monkeypatch):
    _fake_tool(monkeypatch, {"error": "boom"})

    chunks, _ = _run(monkeypatch, _tool_turn(), [_delta("done")])

    assert _tool_chunks(chunks)[-1]["is_error"] is True


def test_unserializable_result_becomes_a_clean_error(monkeypatch):
    _fake_tool(monkeypatch, {"value": 10**5000})

    chunks, client = _run(monkeypatch, _tool_turn(id="big"), [_delta("done")])

    finished = _tool_chunks(chunks)[-1]
    expected = {"error": "resultado no serializable (ValueError)"}
    assert finished["result"] == expected
    assert finished["is_error"] is True
    tool_message = client.requests[1]["messages"][-1]
    assert tool_message["tool_call_id"] == "big"
    assert json.loads(tool_message["content"]) == expected
    assert chunks[-1] == "done"


# --------------------------------------------------------------------- #
# Rounds, ids and separators
# --------------------------------------------------------------------- #


def test_round_limit_stops_with_a_notice(monkeypatch):
    _configure(monkeypatch, max_tool_rounds=2)
    seen = _fake_tool(monkeypatch)

    chunks, client = _run(monkeypatch, _tool_turn(), _tool_turn())

    assert len(client.requests) == 2
    assert len(seen) == 2
    assert chunks[-1] == TOO_MANY


def test_generated_tool_call_ids_are_unique_across_rounds(monkeypatch):
    _fake_tool(monkeypatch)
    two_calls = [
        _delta(tool_calls=[_call(index=0, name="echo"), _call(index=1, name="echo")]),
    ]

    chunks, client = _run(monkeypatch, two_calls, two_calls, [_delta("done")])

    ids = [c["tool_call_id"] for c in _tool_chunks(chunks) if "result" not in c]
    assert len(ids) == 4
    assert all(ids)
    assert len(set(ids)) == 4
    history = client.requests[-1]["messages"]
    assert [m["tool_call_id"] for m in history if m["role"] == "tool"] == ids
    assert [c["id"] for m in history for c in m.get("tool_calls", [])] == ids


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ("before", "after", "before\n\nafter"),
        ("before", None, "before"),
        (None, "after", "after"),
        (None, None, ""),
        ("  \n", "after", "  \nafter"),
    ],
)
def test_separator_only_between_text_around_a_tool_round(monkeypatch, before, after, expected):
    _fake_tool(monkeypatch)
    first = ([_delta(before)] if before else []) + _tool_turn()

    chunks, _ = _run(monkeypatch, first, [_delta(after)] if after else [])

    assert _text(chunks) == expected


def test_separator_survives_a_silent_round_and_is_emitted_once(monkeypatch):
    _fake_tool(monkeypatch)

    chunks, _ = _run(
        monkeypatch,
        [_delta("before"), *_tool_turn()],
        _tool_turn(),
        [_delta("after "), _delta("more")],
    )

    assert _text(chunks) == "before\n\nafter more"


def test_separator_applies_to_text_released_only_at_flush(monkeypatch):
    _fake_tool(monkeypatch)

    chunks, _ = _run(monkeypatch, [_delta("before"), *_tool_turn()], [_delta("<thi")])

    assert _text(chunks) == "before\n\n<thi"


# --------------------------------------------------------------------- #
# Feature fallbacks
# --------------------------------------------------------------------- #

NO_TOOLS_ERROR = {"error": {"message": "model does not support tools"}}
NO_EFFORT_ERROR = {"error": {"message": "unknown field reasoning_effort"}}


@pytest.mark.parametrize(
    ("status", "body", "dropped", "kept"),
    [
        (400, NO_TOOLS_ERROR, "tools", "reasoning_effort"),
        (400, NO_EFFORT_ERROR, "reasoning_effort", "tools"),
    ],
    ids=["tools", "reasoning-effort"],
)
def test_rejected_feature_is_retried_once_for_free(monkeypatch, status, body, dropped, kept):
    _configure(monkeypatch, max_tool_rounds=1)
    error = _status_error(status, body)

    chunks, client = _run(monkeypatch, error, [_delta("ok")], reasoning_effort="high")

    assert chunks == ["ok"]
    first, second = client.requests
    assert dropped in first
    assert dropped not in second
    assert kept in second

    # The rejection is remembered for the next message.
    _, again = _run(monkeypatch, [_delta("ok")], reasoning_effort="high")
    assert dropped not in again.requests[0]
    assert kept in again.requests[0]


def test_both_fallbacks_do_not_consume_the_only_round(monkeypatch):
    _configure(monkeypatch, max_tool_rounds=1)

    chunks, client = _run(
        monkeypatch,
        _status_error(400, NO_TOOLS_ERROR),
        _status_error(422, NO_EFFORT_ERROR),
        [_delta("ok")],
        reasoning_effort="high",
    )

    assert chunks == ["ok"]
    assert len(client.requests) == 3
    assert "tools" not in client.requests[-1]
    assert "reasoning_effort" not in client.requests[-1]


@pytest.mark.parametrize(
    "body", [NO_TOOLS_ERROR, NO_EFFORT_ERROR], ids=["tools", "reasoning-effort"]
)
def test_a_repeated_rejection_fails_instead_of_looping(monkeypatch, body):
    chunks, client = _run(
        monkeypatch,
        _status_error(400, body),
        _status_error(400, body),
        reasoning_effort="high",
    )

    assert len(client.requests) == 2
    assert len(chunks) == 1
    assert body["error"]["message"] in chunks[0]


# --------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (
            openai.APITimeoutError(request=SimpleNamespace(headers={})),
            "la petición excedió el tiempo de espera (LLM_REQUEST_TIMEOUT)",
        ),
        (
            openai.APIConnectionError(request=SimpleNamespace(headers={})),
            "no se pudo conectar con http://fake.invalid/v1",
        ),
        (
            _status_error(401, {"error": {"message": "bad key"}}, openai.AuthenticationError),
            "HTTP 401: bad key",
        ),
        (
            _status_error(404, {"message": "no such model"}, openai.NotFoundError),
            "HTTP 404: no such model",
        ),
        (
            _status_error(429, {"error": "slow down"}, openai.RateLimitError),
            "HTTP 429: slow down",
        ),
        (
            _status_error(502, ValueError("not json"), openai.InternalServerError),
            "HTTP 502: request failed",
        ),
        (_status_error(400, {}, openai.BadRequestError), "HTTP 400: request failed"),
        (RuntimeError("boom"), "RuntimeError: boom"),
    ],
    ids=["timeout", "connection", "401", "404", "429", "non-json", "empty-body", "other"],
)
def test_describe_error(error, expected):
    assert llm.describe_error(error, PROVIDER) == expected


def test_describe_error_without_provider_and_truncation():
    error = openai.APIConnectionError(request=SimpleNamespace(headers={}))

    assert llm.describe_error(error) == "no se pudo conectar con el servidor"
    assert len(llm.describe_error(RuntimeError("x" * 1000))) == 500


def test_errors_redact_credentials_in_provider_url():
    provider = Provider(
        key="secret",
        label="Secret LLM",
        base_url="https://alice:topsecret@fake.invalid/v1",
        api_key="",
    )
    error = openai.APIConnectionError(request=SimpleNamespace(headers={}))

    described = llm.describe_error(error, provider)
    failed = llm._failure(error, provider, "model-x")

    assert "topsecret" not in described
    assert "https://fake.invalid/v1" in described
    assert "topsecret" not in failed
    assert "https://fake.invalid/v1" in failed


@pytest.mark.parametrize("when", ["create", "mid-stream"])
@pytest.mark.parametrize(
    "error",
    [
        openai.APITimeoutError(request=SimpleNamespace(headers={})),
        openai.APIConnectionError(request=SimpleNamespace(headers={})),
        _status_error(503, {"error": {"message": "overloaded"}}, openai.InternalServerError),
        RuntimeError("boom"),
    ],
    ids=["timeout", "connection", "status", "other"],
)
def test_errors_end_the_stream_with_a_failure_notice(monkeypatch, error, when):
    turn = error if when == "create" else [_delta("partial"), error]

    chunks, client = _run(monkeypatch, turn)

    assert len(client.requests) == 1
    assert chunks[:-1] == ([] if when == "create" else ["partial"])
    failure = chunks[-1]
    assert failure.startswith("\n\n> **No se pudo obtener respuesta de Fake LLM** ")
    assert "`model-x` en `http://fake.invalid/v1`" in failure
    assert f"> {llm.describe_error(error, PROVIDER)}" in failure
    assert failure.endswith(f"> {PROVIDER.help}")


# --------------------------------------------------------------------- #
# Client construction
# --------------------------------------------------------------------- #


def test_client_uses_configured_timeouts_and_is_cached(monkeypatch):
    _configure(monkeypatch, request_timeout=33.0)

    client = llm._client(PROVIDER)
    try:
        assert isinstance(client.timeout, openai.Timeout)
        assert client.timeout.connect == 10.0
        assert client.timeout.read == 33.0
        assert client.timeout.write == 33.0
        assert client.timeout.pool == 33.0
        assert client.max_retries == 1
        assert client.api_key == "not-needed"
        assert str(client.base_url) == "http://fake.invalid/v1/"
        assert llm._client(PROVIDER) is client
    finally:
        asyncio.run(client.close())
