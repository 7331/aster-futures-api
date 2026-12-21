# Aster Futures API design

The library runs inside the caller's event loop. It handles exchange communication and validation. Applications own persistent storage, credentials, position sizing policy and decisions to submit or cancel an order. The optional CLI reads public quotes.

## Where a change belongs

| Package under `backend/aster_futures_api` | Responsibility |
| --- | --- |
| `__init__.py` | Lazy public imports and the supported names in `__all__` |
| `cli.py` and `__main__.py` | Typer commands and the optional CLI entry point |
| [lifespan](backend/aster_futures_api/lifespan/lifespan.md) | Open and close resources. Run a CLI operation and separate JSON output from diagnostics. |
| [market](backend/aster_futures_api/market/market.md) | Contract selection, market queries, listing lifetime and single-symbol subscriptions |
| [trading](backend/aster_futures_api/trading/trading.md) | Account checks, order submission, settlement and recovery |
| [infrastructure/aster_api](backend/aster_futures_api/infrastructure/aster_api/aster_api.md) | HTTPX transport, signed endpoints, request signing, rate limits and shared primitives |
| [infrastructure/aster_market](backend/aster_futures_api/infrastructure/aster_market/aster_market.md) | Public REST endpoints, listing filters and market response validation |
| [infrastructure/aster_streams](backend/aster_futures_api/infrastructure/aster_streams/aster_streams.md) | WebSocket validation, health, reconnection and shutdown |

Commands invoke services. Services depend on clients and typed responses. The market and trading domains are independent. Connection code cannot import a use case. Put an endpoint path, its wire parameters and its response parser in the appropriate exchange client. Keep workflow decisions in the owning service.

## Adding an operation

1. Decide what evidence the caller needs. Reuse an existing response shape when it describes the same data. Put wire models, closed enums and exception types in the owning package's `schemas.py`. Use a frozen Pydantic model with aliases for exchange names and a tuple for nested snapshots. A missing value must be distinguishable from a real zero.
2. Add a typed client method. Check any symbol or order identity returned by the exchange. A V3 error can be inside an HTTP success. The common transport handles status checks, code classification and parsing errors. Keep response bodies and signed fields out of exception text.
3. Give the service one public operation. Normalize symbols and validate inputs there. Use a single positional subject followed by keyword-only parameters. Include units in names. Use `get_` for a required value, `find_` for an optional result, `list_` for a list and `stream_` for a feed.
4. Export the application-facing types through `aster_futures_api`. Add a public command only if useful. Keep command-specific formatting in the CLI lifetime code.
5. Exercise the success and failure cases. Replay ambiguous submissions with the offline exchange and assert the HTTP method sequence. Exercise stream failures with a local WebSocket server. Use the public check for changes to live response formats.

## Ownership and errors

A session has one HTTPX client and one stream manager. Reuse a session inside an event loop. A shared `RateLimits` instance coordinates a quota only when supplied explicitly. Listing and leverage snapshots last ten minutes. Fee snapshots last one day and are bounded by symbol count. Each refresh has one owner. Expired values are unavailable on a failed refresh. Closing the session drops its snapshots and closes its network resources.

A request refusal and an unknown submission require different action. A failure to read an existing order says nothing about whether the original request succeeded. An unresolved order keeps its original client order ID and submission time. An absent order needs a second lookup after exchange time passes the ten-second nonce window plus a three-second visibility margin. A known exchange ID, a matching order and a final execution are distinct pieces of evidence.

The application configures structlog and supplies its signer. The CLI starts uvloop and writes JSON to stdout and logs to stderr. Do not configure logging or open sockets at import time.

## Checks

The package targets Python 3.15 in project metadata, Ruff, ty and the repository interpreter pin. The checks in [the hook configuration](.pre-commit-config.yaml) also run on GitHub. From the repository root run `uvx --from prek==0.6.2 prek run --stage pre-push --all-files`.

Ruff checks formatting, imports and banned APIs. ty checks the package, tooling and examples. The rule fixtures make each banned API and each strict type rule fail on a known violation. The Python 3.15 AST check also reads files with lazy imports. Import Linter enforces dependencies between packages. Deptry checks dependency declarations. The staged commit hook checks for secrets. All automated exchange traffic uses synthetic replies or loopback servers.

The [usage guide](README.md) covers the optional live public check, wheel build, API migration and recovery outcomes.
