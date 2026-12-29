# Changelog

All notable changes to this project are documented in this file.

## [0.2.0] - 2026-12-29

### Security

- Updated frontend lock to `vite` 8.3.8 (fixes `CVE-2026-140097` / `GHSA-p4f5-76q4-ffq7`) and `react-router` 8.5.5 (fixes `CVE-2026-139995` / `GHSA-2rq8-3rm6-2w8f` and `CVE-2026-139996` / `GHSA-qhgm-jj2j-75wj`), plus `ws` 8.23.0 override.
- `ChatState.set_model` now rejects models not present in the active provider's offered model list, preventing clients from bypassing configured allowlists (`*_MODELS`).
- `ChatState.set_temperature` now validates empty, non-numeric, and non-finite inputs and clamps temperature to `[0.0, 1.5]`.
- Redacted embedded `user:password@` credentials from provider URLs before exposing `base_url` or connection errors to the browser UI (`redact_url` / `Provider.display_url`).
- `docker-compose.yml` now binds the chatbot port to `127.0.0.1` by default (`CHATBOT_BIND=127.0.0.1`; set `CHATBOT_BIND=0.0.0.0` to expose on the LAN).
- Hardened numeric environment variable parsing (`LLM_TEMPERATURE`, `LLM_MAX_TOKENS`, `LLM_MAX_TOOL_ROUNDS`, `LLM_REQUEST_TIMEOUT`, `CHAT_STREAM_INTERVAL`) against negative, zero, or non-finite values.
- Updated `github/codeql-action` to `v4.39.7` (`GHSA-r4rr-x8p7-qv2x` / `GHSA-xxjw-29hm-5vc9`).

### Changed

- Require **Reflex 0.12.0** or newer (`reflex` 0.10.1 -> 0.12.1.post1) and **reflex-assistant-ui 0.3.0** or newer (`0.2.0 -> 0.3.0`).
- Updated `openai` 3.41.0 -> 3.76.1, `python-dotenv` 1.2.4 -> 1.2.5, `starlette` 1.7.0 -> 1.11.2, `granian` 2.8.5 -> 3.0.0, `pydantic` 2.13.5 -> 2.14.4, `redis` 7.4.1 -> 8.2.1, `ruff` 0.17.3 -> 0.17.8, and transitive Reflex packages.
- Updated `Dockerfile` uv base image (`UV_VERSION=0.14`) and `astral-sh/setup-uv` (`v10.4.2`).

### Fixed

- Configured Dependabot with `package-ecosystem: bun` for `/reflex.lock` (`open-pull-requests-limit: 0`) so Dependabot security updates use Bun instead of failing under `npm_and_yarn`.
- Excluded `.umbral` in `.dockerignore`.
- Updated `tests/test_llm.py` request/response fakes for `openai>=3.76.1` header scrubbing.

## [0.1.2] - 2026-12-29

### Security

- The calculator tool now limits expression length (500 characters) and the size of integers, including intermediate results (14,000 bits), to prevent denial of service through nested powers.

### Fixed

- The calculator rejects booleans and non-real or non-finite values, and returns clear errors for division by zero, overflow and deeply nested expressions.
- Tool results that cannot be serialized (such as integers over Python's 4300-digit limit) return a clean error.
- Tool arguments that are too deeply nested or contain oversized numbers no longer break the reply.
- Retries without a feature the provider rejected no longer consume a tool round.
- Text before and after a tool call is separated.
- `openai.Timeout` replaces `httpx.Timeout`, so `httpx` is no longer imported directly.

### Changed

- Updated `reflex` 0.10.0 -> 0.10.1.
- Updated `reflex-assistant-ui` 0.1.0 -> 0.2.0.
- Updated `openai` 3.19.2 -> 3.41.0.
- Updated `python-dotenv` 1.2.3 -> 1.2.4.
- Updated `pytest` 9.1.1 -> 9.2.0.
- Updated `ruff` 0.17.2 -> 0.17.3.
- Updated transitive Reflex packages (`reflex-base`, `reflex-build-sdk`, `reflex-components-*`, `reflex-hosting-cli`).
- Refreshed the frontend lock, including React and React DOM 19.2.8 -> 19.3.1 and Vite 8.2.2 -> 8.3.4.
- The CI quality workflow installs with `uv sync --locked`, enables the uv cache and runs the locked Ruff through `uv run` instead of `uvx`.
- Updated the commit SHA pins of GitHub Actions in the quality, release and security workflows.

### Added

- Tests for the tools, the LLM client and the chat state (`tests/test_tools.py`, `tests/test_llm.py`, `tests/test_state.py`).
