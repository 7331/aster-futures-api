The market service normalizes a symbol once, validates query ranges and reads quotes, order books, trades, funding and candles through the market client. One listing snapshot supplies both contract metadata and trading filters. A missing symbol does not trigger a second download. Call refresh_exchange_information when you need to reload listings early.

A single-contract subscription checks the contract and opens one channel. Applications that need many contracts can read each mark batch once and distribute it to their consumers.
