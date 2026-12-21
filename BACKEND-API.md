# Aster API design

The application opens the HTTPX clients and constructs just the services it needs. Each REST service receives `httpx_client` as its only dependency. [MarketAPI](backend/aster_futures_api/market/service.py) uses a public client. [AccountAPI](backend/aster_futures_api/account/service.py) and [OrdersAPI](backend/aster_futures_api/orders/service.py) share a signed client. [StreamsAPI](backend/aster_futures_api/streams/service.py) manages its WebSocket connections separately.

## Adding an endpoint

1. Put queries, form bodies and replies in the domain's `models.py`. [Parameters and Response](backend/aster_futures_api/models.py) provide the shared field names and serialization rules. Use explicit aliases for exchange abbreviations and include the unit in timestamp names.
2. Add a keyword-only method in the domain's `service.py`. Pass a single symbol directly. For grouped fields use `params=query.to_params()` or `data=body.to_params()`. Call `response.raise_for_status()` and parse `response.content` with `model_validate_json` or `TypeAdapter.validate_json`.
3. Log one successful result through structlog. Keep HTTPX exceptions intact. Exclude credentials, signatures and signed parameters from logs.
4. Keep application decisions in the caller, including how to handle a mismatched order, how to size an entry and whether a quote is fresh enough to act on.

## Transport

[client.py](backend/aster_futures_api/client.py) owns the HTTPS endpoint, HTTPX timeout, public GET retries and signing. The public client retries transient reads. The signed client has no retry transport. [Aster V3](https://github.com/asterdex/api-docs/blob/master/V3%28Recommended%29/EN/aster-finance-futures-api-v3.md#general-information-on-endpoints) uses a signed query for GET and a signed form for POST and DELETE. The [HTTPX request target](https://www.python-httpx.org/advanced/extensions/#target) carries the signed query while keeping it out of the displayed URL.

The application owns credentials, rate limits, caches and order persistence. To record the exact signing time before submission, obtain `signer.next_nonce_microseconds()`, save it with the order and set `nonce_microseconds` on the body. See [order recovery](README.md#failures-and-retries).

The [stream client](backend/aster_futures_api/streams/client.py) handles disconnects, idle deadlines and out-of-order frames. The caller owns gap filling and distribution to other consumers.

## Checks

The [repository hooks](.pre-commit-config.yaml) and [CI](.github/workflows/ci.yml) use the locked environment. The full command is `uvx --from prek==0.6.2 prek run --stage pre-push --all-files`.

Ruff checks imports, formatting, signatures and banned APIs. The project omits docstring and copyright requirements, lets the formatter manage trailing commas and allows runtime imports for Pydantic annotations. Error messages belong at the raise site. The rule fixture verifies the configured bans and strict ty rules. Import Linter checks module boundaries. Deptry verifies dependencies. The pre-commit hook checks staged changes for secrets.

The [offline HTTP tests](e2e/offline_exchange.py) cover signing, native errors, retries, parsing and cancellation replies. The [stream tests](e2e/stream_contracts.py) and [recovery exercise](e2e/stream_recovery.py) cover malformed updates, cancellation, connection loss, idle streams and reconnects.
