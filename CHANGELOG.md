# Changelog

All notable changes to this project are documented in this file.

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
