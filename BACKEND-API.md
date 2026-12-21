# Aster API design

The package has one root [service](backend/aster_futures_api/service.py). `AsterAPI` receives an HTTPX client and builds four groups of operations. The [lifespan](backend/aster_futures_api/lifespan.py) opens and closes resources for callers that want the library to own them. Importing a module performs no network access.

## Where a change belongs

| Change | File |
| --- | --- |
| A method, its path, arguments and response validation | The domain's `service.py` |
| Pydantic response fields and request bodies | The domain's `models.py` |
| Values shared between domains | Root `models.py` and `enums.py` |
| REST and WebSocket URLs and HTTP timeout | Root `service.py` |
| HTTP status checks, V3 response codes and rate limits | [responses.py](backend/aster_futures_api/responses.py) |
| Signer, nonce generation and signed HTTPX requests | [account/authentication.py](backend/aster_futures_api/account/authentication.py) |
| Stream deadlines, reconnects and consumer shutdown | [streams/service.py](backend/aster_futures_api/streams/service.py) |

The REST groups are [market](backend/aster_futures_api/market/service.py), [account](backend/aster_futures_api/account/service.py) and [orders](backend/aster_futures_api/orders/service.py). The fourth group owns WebSocket subscriptions. Only the root service imports and composes the domain services. Domain models can be imported directly by callers. Keep `__init__.py` files empty.

## Adding an endpoint

1. Reuse an existing model if it describes the same data. The shared bases map snake case to camel case. Declare explicit aliases for exchange abbreviations, timestamps with units and irregular names. Represent prices and quantities with `Decimal`.
2. Add a keyword-only method in the owning service. Use `fetch_` for reads, `find_` for a lookup with a documented absent result, `stream_` for feeds and the operation name for writes. Return one response or one page. Leave pagination and multi-request decisions to the caller.
3. Apply the shared response checks. Aster can return an error code with HTTP 200. Decode JSON once and validate the resulting object with Pydantic. Check identifiers against the request. Log successful operations through the module's structlog logger. Exclude signed fields and raw bodies.
4. Exercise valid and malformed replies with `httpx.MockTransport`. For writes, assert the HTTP method sequence. Use a loopback server for stream behavior. Keep the [public check](e2e/public_market.py) read-only.

## Request safety

Public GETs retry transient failures at most twice. Signed reads and writes never retry. A signed GET adds its query inside the transport and restores the clean URL before HTTPX logs the request. Writes carry form data. Signed requests require HTTPS and disable redirects.

On an ambiguous order submission the caller receives the original identity, nonce timestamp and cause. Both an immediate reply and a later lookup must match the submitted terms. A lookup also needs the order creation time. A final partial fill can be settled without being fully filled. Only the caller knows which pending state to retain and when to reconcile.

A rate limit can affect the host, the IP or new orders. Use one `RateLimits` instance per session, or share it explicitly if several sessions consume the same quota.

## Checks

The [repository hooks](.pre-commit-config.yaml) and [CI](.github/workflows/ci.yml) use the locked environment. The full command is `uvx --from prek==0.6.2 prek run --stage pre-push --all-files`.

Ruff checks imports, formatting, signatures and banned APIs. The project omits docstring and copyright requirements, lets the formatter manage trailing commas and allows runtime imports for Pydantic annotations. Error messages belong at the raise site. The rule fixture verifies the configured bans and strict ty rules. Import Linter checks module boundaries. Deptry verifies dependencies. The pre-commit hook checks staged changes for secrets.

The [offline HTTP tests](e2e/offline_exchange.py) cover signing, quotas, parsing and order identity. The [stream tests](e2e/stream_contracts.py) and [recovery exercise](e2e/stream_recovery.py) cover malformed updates, cancellation, connection loss, idle streams and reconnects.
