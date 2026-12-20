# Aster Futures API

This is a Python client library and optional public CLI. Keep recording, database access, strategy rules, wallet files and trading decisions in the consuming applications. Keep CLI and wallet dependencies optional.

Use the public imports in `aster_futures_api`. The CLI calls the service. The service uses the HTTP and WebSocket clients. Keep the exception types, enums and wire models in `schemas.py`. Applications configure structlog.

Automatic REST retries apply only to public reads. Preserve the client order ID lookup after an ambiguous submission. Keep credentials and signed request parameters out of logs. Run checks without account access or real orders.

From `backend/`, run `uv run --locked ruff check .`, `uv run --locked ruff format --check .`, `uv run --locked ty check .`, `uv run --locked deptry .` and `uv run --locked lint-imports`. The manual checks in the README use public market data or a local server.
