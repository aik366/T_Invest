# AGENTS.md

Personal T-Bank (Tinkoff) Invest dashboard plus a reusable wrapper library over the official
`t-tech-investments` gRPC SDK. User-facing output, comments, and docstrings are in Russian —
match that when editing.

## Run / verify

- Python 3.14 (see `pyproject.toml`). Local venv: `.\.venv\Scripts\python.exe`.
- Application: `bot_run.bat` or `python main.py` **from the repo root**. `main.py` resolves
  `.env` and `payouts.json` by relative path, so another CWD breaks token loading and payouts.
- Compact widget: `python run.py` — an always-on-top tkinter window in the bottom-right corner
  (70×48 mm by default) with total value, daily income, the MOEX index, a manual refresh button,
  and a countdown to the next auto-refresh; refreshes every 10 minutes in a background thread and
  needs the same `.env` (`INVEST_TOKEN`).
- Unit tests (offline, no fixtures): `python -m pytest invest_sdk/tests/test_money.py invest_sdk/tests/test_cache.py invest_sdk/tests/test_models.py invest_sdk/tests/test_statistics.py invest_sdk/tests/test_indicators.py -q`
  — 60 tests pass. The `.venv` has no pytest; the system `python` does.
- **Do not run bare `pytest invest_sdk/tests`**: `integration_test.py` is a live-API script, not a
  pytest module; its `test_*` functions take an undefined `client` fixture and produce 7 errors.
  Run it explicitly with a token: `python -m invest_sdk.tests.integration_test [--sandbox]`
  (`INVEST_TOKEN` / `INVEST_SANDBOX_TOKEN`).
- **Do not `pip install -e .`**: `pyproject.toml` declares
  `build-backend = "setuptools.backends._legacy:_Backend"`, which does not exist in setuptools 83.
  `invest_sdk` is imported from the repo root, not installed.
- Optional extras (`excel`, `pdf`, `charts`) are not installed in `.venv`; exporters/charts raise
  `ImportError` with an install hint until added.
- `python -m invest_sdk.examples.indicators_demo` runs offline; `basic_usage.py` needs a sandbox token.

## Architecture

Chain: `t_tech.invest` protobuf SDK → `invest_sdk/services/*` → `Repository` (TTL cache) →
`InvestClient` (`bootstrap.create_client`) → `main.py`.

- `services/*` is the only layer that calls the SDK; it converts `Quotation`/`MoneyValue`
  (units + nano) into `Decimal` and returns dataclasses from `models.py`.
- `models.py` are frozen, slotted dataclasses. All money/prices are `Decimal`, never `float`.
- `Repository` caches by key with the `cache_ttl` passed to `create_client` (default 300 s);
  order books are intentionally uncached.
- `Statistics` and `Money` are pure and SDK-free; keep calculations there instead of in `main.py`.
- `main.py` is an interactive console report (colored fixed-width tables) that deliberately
  bypasses the wrapper for cursor-paged operations and raw order books via `client._sdk`.
  Operation `type` values are magic numbers (21/43 dividends, 23 coupons, 22/7/18 sells,
  1/54/51/60 deposits) — update call sites together if touching them.
- `printer.py` is currently unused by `main.py` and expects `dict`s, not the SDK dataclasses;
  don't assume it is wired into the output path.

## Gotchas

- `.env` contains `INVEST_TOKEN` and `SSL_TBANK_VERIFY`; it is gitignored. Never print or commit
  the token. `load_token()` reads `.env` from CWD, then falls back to the environment variable.
- `main.py` must keep the `certifi`/`GRPC_DEFAULT_SSL_ROOTS_FILE_PATH` setup before importing
  `t_tech.invest`, otherwise TLS against the API breaks.
- `payouts.json` is user runtime state (ticker → decimal string) rewritten by the payouts menu via
  `save_payouts()`. Don't reformat, reorder, or delete entries; changes here are personal data.
- Interactive menus use unguarded `int(input(...))`, and `main()` runs in a re-prompt loop.
- New code should use type hints and modern syntax already present (`Self`, `slots=True`,
  PEP 695 generics); every non-package module starts with `from __future__ import annotations`.
