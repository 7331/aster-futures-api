# Aster Futures API

Use Python 3.15 or later. Read [the design guide](BACKEND-API.md) before changing an interface.

This is a library. Keep the package markers empty and the endpoint groups one directory deep. A domain owns its `service.py`, `models.py` and any domain-specific `enums.py`. Keep the HTTPX factory and signing in `client.py`. Applications construct the domain services directly. WebSockets have their own client and service in `streams/`. Applications own command entry points, wallet files, caches, rate limits, strategy decisions, order reconciliation, persistence and structlog configuration.

Reuse one public HTTPX client for market data and one signed client for account and order calls. Each REST method makes one direct request, logs what was asked and the response, calls `response.raise_for_status()` and validates the response. Propagate HTTPX exceptions. Retry only transient public reads. An uncertain submission must preserve the original order identity and signing time. Never log credentials, signatures or signed parameters. Run checks without account access or real orders.

Run `uvx --from prek==0.6.2 prek run --stage pre-push --all-files` from the repository root. The optional [public market check](README.md#development) uses only public endpoints.
