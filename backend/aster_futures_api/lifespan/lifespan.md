The session factories own network resources and inject them into services. The public session supplies market data. A signed session adds account and order services to the same pool. Closing either session ends its subscriptions and expires its cached values.

The optional command runner starts uvloop and routes diagnostics to stderr. Importing the library leaves the application's event loop and logger configuration alone.
