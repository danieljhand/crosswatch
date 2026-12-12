"""Real-data source adapters (spec §8).

The app depends on the `PriceSource` interface from `.data`. This module provides
`YfinanceSource`, the default production adapter, behind that contract. It is
imported lazily so the app still works (offline / mock) when `yfinance` is absent.
"""

from __future__ import annotations

from dataclasses import dataclass

from .data import Bar, PriceSource
from .logs import log

__all__ = ["YfinanceSource", "search_yahoo", "SearchResult"]

# Quote types worth offering in the picker (noise like warrants/options excluded)
SEARCH_TYPES = {"EQUITY", "ETF", "INDEX", "FUTURE", "CRYPTOCURRENCY",
                "MUTUALFUND", "CURRENCY"}


@dataclass(frozen=True)
class SearchResult:
    """One Yahoo search hit, ready to display and fetch."""

    symbol: str
    name: str
    quote_type: str
    exchange: str = ""

    @property
    def category(self) -> str:
        return {"EQUITY": "stock", "ETF": "etf", "INDEX": "index",
                "FUTURE": "commodity", "CRYPTOCURRENCY": "crypto",
                "MUTUALFUND": "fund", "CURRENCY": "forex"}.get(
                    self.quote_type, "other")

    def __str__(self) -> str:
        label = f"{self.name}" if self.name and self.name != self.symbol else self.symbol
        exch = f" · {self.exchange}" if self.exchange else ""
        return f"{label}  ({self.symbol}){exch}"


def search_yahoo(query: str, max_results: int = 15) -> list[SearchResult]:
    """Search Yahoo Finance's full instrument universe (not just the built-in
    universe). Raises RuntimeError on network/API failure."""
    query = query.strip()
    if not query:
        return []
    try:
        import yfinance as yf
    except ImportError as exc:  # pragma: no cover - optional dep
        raise RuntimeError("yfinance is not installed") from exc
    try:
        search = yf.Search(query, max_results=max_results)
    except Exception as exc:
        raise RuntimeError(f"Yahoo search failed for {query!r}: {exc}") from exc
    results: list[SearchResult] = []
    seen: set[str] = set()
    for q in getattr(search, "quotes", None) or []:
        sym = (q.get("symbol") or "").strip()
        if not sym or sym in seen:
            continue
        if q.get("quoteType") not in SEARCH_TYPES:
            continue
        seen.add(sym)
        results.append(SearchResult(
            symbol=sym,
            name=(q.get("shortname") or q.get("longname") or "").strip(),
            quote_type=q.get("quoteType") or "OTHER",
            exchange=(q.get("exchange") or "").strip(),
        ))
    log.info("yahoo search %r: %d result(s)", query, len(results))
    return results


class YfinanceSource(PriceSource):
    """Pull daily close bars from Yahoo Finance via `yfinance`.

    yfinance uses index tickers like '^GSPC' directly. Fetches a trailing window
    of calendar days generous enough to yield `min_days` trading bars.
    """

    is_mock = False

    def get_daily_close(self, ticker: str, min_days: int = 210) -> list[Bar]:
        try:
            import yfinance as yf
        except ImportError as exc:  # pragma: no cover - depends on optional dep
            log.error("yfinance not installed: %s", exc)
            raise RuntimeError(
                "yfinance is not installed. Install it with `pip install yfinance` "
                "or run with the mock source."
            ) from exc

        # ~1.5 calendar days per trading day, plus buffer
        period_days = int(min_days * 1.5) + 10
        try:
            df = yf.Ticker(ticker).history(period=f"{period_days}d", auto_adjust=True)
        except Exception as exc:  # network / API errors
            raise RuntimeError(f"failed to fetch {ticker}: {exc}") from exc
        if df is None or df.empty:
            raise RuntimeError(f"no data returned for {ticker}")

        bars: list[Bar] = []
        for idx in df.index:
            close = float(df.loc[idx, "Close"])
            bars.append(Bar(date=idx.date(), close=round(close, 4)))
        return bars
