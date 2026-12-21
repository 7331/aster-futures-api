# Aster Futures API

Use Python 3.15 or later. Read [the design guide](BACKEND-API.md) before changing an interface. This is a library with an optional public CLI. Keep recording, database access, strategy rules, wallet files and trading decisions in consuming applications. Keep CLI and wallet dependencies optional.

Applications import from `aster_futures_api`. Commands call services. Services use the REST and WebSocket clients. Keep exceptions, enums and wire models in the owning package's `schemas.py`. Applications configure structlog.

Automatic REST retries apply only to transient public reads. Preserve the client order ID lookup after an ambiguous submission. A failed lookup must leave the order unresolved. Keep credentials and signed request parameters out of logs. Run checks without account access or real orders.

Run `uvx --from prek==0.6.2 prek run --stage pre-push --all-files` from the repository root. This includes locked dependency sync, Ruff, ty, rule fixtures, design and import checks, Deptry, offline order tests and loopback recovery. The optional live check in [the README](README.md) reads only public market data.
