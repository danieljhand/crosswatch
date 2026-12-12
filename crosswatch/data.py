"""Data layer.

For v1 this ships with a deterministic *mock* source so the TUI runs offline with
no API key. The spec (§8) defines a `PriceSource` interface so a `YfinanceSource`
adapter can replace `MockSource` behind the same contract.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import date, timedelta

# ---------------------------------------------------------------------------
# Domain types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Bar:
    """One daily bar: date + closing price."""

    date: date
    close: float


@dataclass(frozen=True)
class Instrument:
    """A tradable/observable symbol, human name and asset category.

    `category` is one of: index | stock | commodity | crypto. Used for
    grouping/filtering in the selection UI (spec §6.1).
    """

    ticker: str
    name: str
    category: str = "index"

    def __str__(self) -> str:
        return f"{self.ticker}  {self.name}"


# ---------------------------------------------------------------------------
# PriceSource interface + mock adapter
# ---------------------------------------------------------------------------


class PriceSource:
    """Contract for anything that yields daily close bars for a ticker."""

    def get_daily_close(self, ticker: str, min_days: int = 210) -> list[Bar]:
        raise NotImplementedError

    #: False for real data sources, True for demo/mock. The UI uses this to label
    #: provenance and must never present mock data as if it were real.
    is_mock = False


TRADING_DAYS = 260  # ~one year of daily bars for the mock


class MockSource(PriceSource):
    """Deterministic pseudo-random-walk prices. Seeded per ticker so the same
    run always produces the same series (testable, no network).

    Explicit opt-in only (tests, CROSSWATCH_MOCK=1). The UI labels it as DEMO."""

    is_mock = True

    def __init__(self, days: int = TRADING_DAYS) -> None:
        self.days = days

    def get_daily_close(self, ticker: str, min_days: int = 210) -> list[Bar]:
        rng = random.Random(ticker)  # stable per ticker
        base = 1000.0 + rng.random() * 9000.0
        drift = (rng.random() - 0.5) * 0.02
        vol = 0.5 + rng.random() * 1.4
        price = base
        bars: list[Bar] = []
        # start 260 trading days ago, skipping weekends for realism
        start = date.today() - timedelta(days=int(self.days * 1.4))
        d = start
        while len(bars) < self.days:
            if d.weekday() < 5:  # Mon-Fri
                price = price * (1.0 + drift + vol * (rng.random() - 0.5) * 0.02)
                bars.append(Bar(date=d, close=round(price, 2)))
            d += timedelta(days=1)
        return bars


# ---------------------------------------------------------------------------
# Built-in universe (spec §5 / §6)
# ---------------------------------------------------------------------------

CATEGORY_ORDER = ("index", "stock", "commodity", "crypto")

CATEGORY_LABELS = {
    "index": "Indices",
    "stock": "Stocks",
    "commodity": "Commodities",
    "crypto": "Crypto",
}

TICKER_UNIVERSE: list[Instrument] = [
    # indices
    Instrument("^GSPC", "S&P 500", "index"),
    Instrument("^IXIC", "NASDAQ", "index"),
    Instrument("^FTSE", "FTSE 100", "index"),
    Instrument("^N225", "Nikkei 225", "index"),
    Instrument("^GDAXI", "DAX", "index"),
    Instrument("^DJI", "Dow Jones", "index"),
    Instrument("^VIX", "CBOE VIX", "index"),
    Instrument("^HSI", "Hang Seng", "index"),
    # stocks
    Instrument("NVDA", "NVIDIA", "stock"),
    Instrument("AMZN", "Amazon", "stock"),
    Instrument("MSFT", "Microsoft", "stock"),
    Instrument("AAPL", "Apple", "stock"),
    # commodities (Yahoo futures tickers)
    Instrument("GC=F", "Gold", "commodity"),
    Instrument("SI=F", "Silver", "commodity"),
    Instrument("HG=F", "Copper", "commodity"),
    Instrument("PL=F", "Platinum", "commodity"),
    Instrument("CL=F", "Crude Oil (WTI)", "commodity"),
    Instrument("NG=F", "Natural Gas", "commodity"),
    # crypto
    Instrument("BTC-USD", "Bitcoin", "crypto"),
]


def universe_sorted() -> list[Instrument]:
    """Universe ordered by category (index → stock → commodity → crypto),
    then by ticker — the canonical display order for the selection UI."""
    return sorted(
        TICKER_UNIVERSE,
        key=lambda i: (CATEGORY_ORDER.index(i.category)
                       if i.category in CATEGORY_ORDER else 99,
                       i.ticker),
    )


def matches_filter(inst: Instrument, query: str) -> bool:
    """Case-insensitive substring search on ticker, name and category."""
    if not query:
        return True
    q = query.lower()
    return (q in inst.ticker.lower()
            or q in inst.name.lower()
            or q in inst.category.lower())

_INSTRUMENT_BY_TICKER = {i.ticker: i for i in TICKER_UNIVERSE}

#: display names for tickers added via Yahoo-wide search, persisted in config
_CUSTOM_NAMES: dict[str, str] = {}


def register_custom_names(names: dict[str, str]) -> None:
    """Register display names for non-universe (Yahoo-searched) tickers."""
    _CUSTOM_NAMES.update(names)


def instrument_for(ticker: str) -> Instrument:
    try:
        return _INSTRUMENT_BY_TICKER[ticker]
    except KeyError:
        return Instrument(ticker, _CUSTOM_NAMES.get(ticker, ticker), "other")


def _round(x: float) -> float:
    return math.floor(x * 100.0) / 100.0
