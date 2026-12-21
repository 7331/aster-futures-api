# Aster API design

The [root service](backend/aster_futures_api/service.py) composes [market](backend/aster_futures_api/market/service.py), [account](backend/aster_futures_api/account/service.py) and [orders](backend/aster_futures_api/orders/service.py) on one supplied HTTPX client. The [stream service](backend/aster_futures_api/streams/service.py) has its own lifetime. Import domain models directly and keep the package markers empty.

## Where a change belongs

| Change | File |
| --- | --- |
| HTTP paths, methods, status checks and success logs | Each domain's `service.py` |
| Typed queries, request bodies and replies | Each domain's `models.py` |
| Shared types, aliases and exchange response codes | Root `models.py` and `enums.py` |
| Connection defaults, timeouts and credentials | [configuration.py](backend/aster_futures_api/configuration.py) |
| HTTPX lifetime, authentication callback and retries | [client.py](backend/aster_futures_api/client.py) |
| V3 signing and nonce generation | [authentication.py](backend/aster_futures_api/authentication.py) |
| WebSocket ownership, reconnects and message ordering | [streams/client.py](backend/aster_futures_api/streams/client.py) |

## Adding an endpoint

1. Derive queries from `AsterQuery`, form data from `AsterBody` and response objects from `AsterResponse`. Use `Aster…Query` and `Aster…Body` for request types. The shared models map snake case to camel case. Declare explicit aliases for exchange abbreviations and include timestamp units in field names.
2. Add a keyword-only method in the owning service. Use `fetch_` for reads, `stream_` for feeds and the operation name for writes. Make one direct HTTPX call. Use `params=query.to_params()` or `data=body.to_data()`. Pass `auth=None` on public calls and `auth=self.authentication` on account and order calls.
3. Call `response.raise_for_status()` and parse `response.content` with `model_validate_json` or `TypeAdapter.validate_json`. Use [Pydantic validation context](https://docs.pydantic.dev/latest/concepts/validators/#validation-context) to match the response to the requested symbol or order ID. Log success once through structlog. Keep HTTPX exceptions intact and exclude credentials, signatures and raw payloads from logs.

## Request safety

`open_aster_api_httpx_client` creates a client for one event loop. Public GET requests can retry transient failures up to three times. Signed GET requests disable retries and use the [HTTPX request target](https://www.python-httpx.org/advanced/extensions/#target) so the displayed URL contains only the original query. Signed writes use form data. The signer accepts only V3 paths on the configured HTTPS host. Redirects stay disabled.

The application owns credential storage, caching, rate limits, sizing, order persistence and settlement. It can supply the exact nonce on an order body to persist the corresponding timestamp before submission. The API checks reply shape and identity. The application reconciles execution terms and creation time against the saved request. See [the examples](README.md#failures-and-retries).

## Checks

The [repository hooks](.pre-commit-config.yaml) and [CI](.github/workflows/ci.yml) use the locked environment. The full command is `uvx --from prek==0.6.2 prek run --stage pre-push --all-files`.

Ruff checks imports, formatting, signatures and banned APIs. The project omits docstring and copyright requirements, lets the formatter manage trailing commas and allows runtime imports for Pydantic annotations. Error messages belong at the raise site. The rule fixture verifies the configured bans and strict ty rules. Import Linter checks module boundaries. Deptry verifies dependencies. The pre-commit hook checks staged changes for secrets.

The [offline HTTP tests](e2e/offline_exchange.py) cover signing, native errors, retries, parsing and order identity. The [stream tests](e2e/stream_contracts.py) and [recovery exercise](e2e/stream_recovery.py) cover malformed updates, cancellation, connection loss, idle streams and reconnects.
