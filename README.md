# Crosswatch

A terminal dashboard (Textual TUI) for tracking **moving-average trends and
cross signals** across major stock indices, stocks and commodities.

It computes 7/14/30/50/200-day moving averages from Yahoo Finance data,
detects rule-based technical signals, and surfaces plain-language prompts —
built for daily review, not real-time trading.

> This is an analysis/decision-support tool, **not financial advice**.

## Licence & data

Code: [MIT](LICENSE) © 2026 Daniel J Hand.

Market data is fetched from [Yahoo Finance](https://finance.yahoo.com/) via
[yfinance](https://github.com/ranaroussi/yfinance) and is subject to Yahoo's
terms of service; this project does not grant any rights over that data.

## Features

- **Track what you care about** — 19 curated instruments out of the box
  (S&P 500, NASDAQ, FTSE 100, Nikkei 225, DAX, Dow Jones, VIX, Hang Seng,
  NVDA, AMZN, MSFT, AAPL, Gold, Silver, Copper, Platinum, WTI Crude,
  Natural Gas, Bitcoin), grouped by category.
- **Search all of Yahoo Finance** — type to live-filter the built-in list,
  or press <kbd>Enter</kbd> to search Yahoo's full instrument universe
  (equities, ETFs, futures, funds, crypto). Any result can be toggled on.
- **Signals per panel** — Golden Cross / Death Cross (50d vs 200d MA),
  price vs 50d MA, short-term 7/14/30 alignment, with cross age staging
  (early / confirmed / matured) and a plain-language action prompt.
- **Definitions on demand** — press <kbd>d</kbd> for plain-language
  explanations of every signal.
- **Real data only** — if a fetch fails, the panel shows an explicit
  "DATA UNAVAILABLE" state. It never silently substitutes dummy numbers.
- **Once-per-day fetch gate** — data is cached in SQLite per trading day;
  <kbd>Shift+R</kbd> forces a refresh.

## Install & run

Requires Python 3.11+ and a terminal with Truecolor support.

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
./run.py
```

Set `CROSSWATCH_MOCK=1` to run offline with clearly-labelled DEMO data
(development/testing only).

## Keys

| Key | Action |
|-----|--------|
| <kbd>←</kbd> <kbd>→</kbd> <kbd>↑</kbd> <kbd>↓</kbd> | Move focus between panels |
| <kbd>e</kbd> | Edit tracked instruments (live filter; <kbd>Enter</kbd> = Yahoo-wide search) |
| <kbd>space</kbd> | Toggle an instrument (selection screen) |
| <kbd>t</kbd> | Cycle focused panel's time range (3M/6M/1Y/5Y) |
| <kbd>r</kbd> / <kbd>Shift+R</kbd> | Refresh (R = force, bypasses once-per-day gate) |
| <kbd>d</kbd> | Signal definitions |
| <kbd>?</kbd> / <kbd>F1</kbd> | Help |
| <kbd>q</kbd> / <kbd>Esc</kbd> | Quit / close overlay |

## Data & configuration

- Data dir: `~/.local/share/crosswatch/` (override with `CROSSWATCH_HOME`)
  - `trends.db` — SQLite price cache + signals
  - `config.json` — selected tickers, ranges, custom names
  - `crosswatch.log` — rotating diagnostic log (set `CROSSWATCH_LOG=debug`
    for console output too)

## Tests

```bash
python -m unittest discover -s tests
```

## Layout

```
crosswatch/
  data.py        domain types, instrument universe, mock source
  indicators.py  moving averages, cross detection, action prompts (pure)
  sources.py     yfinance adapter + Yahoo-wide search
  storage.py     SQLite cache + JSON config (atomic, corrupt-tolerant)
  logs.py        rotating file logging
  app.py         Textual TUI (dashboard, selection, help, definitions)
run.py           launcher
```

See [SPEC.md](SPEC.md) for the full specification and decision log.
