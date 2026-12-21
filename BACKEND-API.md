# Aster API design

The package has one root [service](backend/aster_futures_api/service.py). `AsterAPI` receives an HTTPX client and builds four groups of operations. The [lifespan](backend/aster_futures_api/lifespan.py) opens and closes resources for callers that want the library to own them. Importing a module performs no network access.

## Where a change belongs

| Change | File |
| --- | --- |
| HTTP paths, methods, status checks and success logs | Each domain's `service.py` |
| Typed queries, request bodies, replies and validation | Each domain's `models.py` |
| Shared types, aliases and exchange response codes | Root `models.py` and `enums.py` |
| Default base URLs and domain composition | [service.py](backend/aster_futures_api/service.py) |
| Requests, timeouts, retries and shutdown | [lifespan.py](backend/aster_futures_api/lifespan.py) |
| V3 signing and nonce generation | [account/authentication.py](backend/aster_futures_api/account/authentication.py) |
| Stream deadlines, reconnects and consumer shutdown | [streams/service.py](backend/aster_futures_api/streams/service.py) |

The REST groups are [market](backend/aster_futures_api/market/service.py), [account](backend/aster_futures_api/account/service.py) and [orders](backend/aster_futures_api/orders/service.py). The fourth group owns WebSocket subscriptions. Import domain models directly and keep the `__init__.py` files empty.

## Adding an endpoint

1. Describe the request and reply in the domain's `models.py`. Derive queries from `AsterQuery`, form data from `AsterBody` and response objects from `AsterResponse`. The bases map snake case to camel case. Declare explicit aliases for exchange abbreviations and timestamps with units. Use `Decimal` for prices and quantities.
2. Add a keyword-only method in the owning service. Use `fetch_` for reads, `stream_` for feeds and the operation name for writes. Make one HTTPX call with `params=query.to_params()` or `data=body.to_data()` where needed. Pass `auth=self.authentication` on account and order calls.
3. Call `response.raise_for_status()`, parse `response.content` with `model_validate_json` or `TypeAdapter.validate_json`, check identifiers and log success once through structlog. Keep HTTPX exceptions intact. Exclude credentials, signatures and raw payloads from logs.
4. Test valid and malformed replies with `httpx.MockTransport`. For writes, assert the HTTP method sequence. Use a loopback server for stream behavior. Keep the [public check](e2e/public_market.py) read-only.

## Request safety

`open_aster` creates a single HTTPX client and a signing function for one event loop. The retry transport retries a transient public read at most twice. The signed GET sets a per-request retry budget of zero. It sends its signed query through the [HTTPX request target](https://www.python-httpx.org/advanced/extensions/#target), so the URL used in diagnostics contains only the original query. Writes use form data. Signed calls require HTTPS on the configured host. Redirects stay disabled.

The application owns order persistence, reconciliation, settlement polling, rate limits and caching. An order submission can supply a synchronous `on_signed` callback to record the nonce timestamp before sending. If the reply is ambiguous, keep the original ID, request and timestamp. Use the model's `require_lookup` to compare the creation time and order terms during reconciliation. See [the examples](README.md#failures-and-retries).

## Checks

The [repository hooks](.pre-commit-config.yaml) and [CI](.github/workflows/ci.yml) use the locked environment. The full command is `uvx --from prek==0.6.2 prek run --stage pre-push --all-files`.

Ruff checks imports, formatting, signatures and banned APIs. The project omits docstring and copyright requirements, lets the formatter manage trailing commas and allows runtime imports for Pydantic annotations. Error messages belong at the raise site. The rule fixture verifies the configured bans and strict ty rules. Import Linter checks module boundaries. Deptry verifies dependencies. The pre-commit hook checks staged changes for secrets.

The [offline HTTP tests](e2e/offline_exchange.py) cover signing, native errors, retries, parsing and order identity. The [stream tests](e2e/stream_contracts.py) and [recovery exercise](e2e/stream_recovery.py) cover malformed updates, cancellation, connection loss, idle streams and reconnects.
