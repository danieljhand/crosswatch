"""Indicator + rule/signal engine (pure, I/O-free). Spec §6–§7."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Iterable, Sequence

from .data import Bar

# Default MA periods (spec §6)
MA_PERIODS: tuple[int, ...] = (7, 14, 30, 50, 200)

# Cross pair (spec §7.1) — MA50 vs MA200
CROSS_SHORT, CROSS_LONG = 50, 200

# Display time ranges (spec §10.3) → approx trading days of history
TIME_RANGES: tuple[str, ...] = ("3M", "6M", "1Y", "5Y")
RANGE_DAYS: dict[str, int] = {"3M": 63, "6M": 126, "1Y": 252, "5Y": 1260}

# Sparkline glyphs, low → high (space is reserved for gaps/no-data)
SPARK_CHARS = "▁▂▃▄▅▆▇█"

# Staging thresholds in trading days (spec §7.2)
EARLY_DAYS = 5
MATURED_DAYS = 30


@dataclass(frozen=True)
class MaPoint:
    """A single moving-average value for a period."""

    period: int
    value: float
    prev: float  # previous day's value, for trend direction
    price_vs_ma: str  # "above" | "below" | "at"


def _sma(closes: Sequence[float], period: int) -> float | None:
    """Simple moving average of the last `period` closes (incl. today)."""
    n = len(closes)
    if n < period:
        return None
    return sum(closes[n - period :]) / period


def compute_ma(closes: Sequence[float], period: int, today: float) -> MaPoint | None:
    """MA for `period` ending today, plus trend vs previous day.

    prev uses the window shifted one day back (i.e. the MA as it was yesterday),
    so 'trend' tells us whether the MA is rising or falling today.
    """
    n = len(closes)
    if n < period + 1:
        return None
    prev_window = closes[n - period - 1 : n - 1]
    cur = _sma(closes, period)
    prev = sum(prev_window) / period
    if cur is None:
        return None
    price_vs_ma = "at" if abs(today - cur) < 0.005 * cur else ("above" if today > cur else "below")
    return MaPoint(period=period, value=round(cur, 2), prev=round(prev, 2), price_vs_ma=price_vs_ma)


@dataclass(frozen=True)
class MaSet:
    """All MAs for one instrument on one day."""

    ticker: str
    as_of: date
    price: float
    points: tuple[MaPoint, ...]  # one per MA_PERIODS

    def point(self, period: int) -> MaPoint | None:
        for p in self.points:
            if p.period == period:
                return p
        return None


def compute_ma_set(bars: Sequence[Bar], periods: Iterable[int] = MA_PERIODS) -> MaSet | None:
    """Compute a full MA set from a daily close series (most-recent bar last)."""
    if not bars:
        return None
    closes = [b.close for b in bars]
    today = closes[-1]
    points: list[MaPoint] = []
    for period in periods:
        m = compute_ma(closes, period, today)
        if m is not None:
            points.append(m)
    if not points:
        return None
    return MaSet(ticker="", as_of=bars[-1].date, price=today, points=tuple(points))


# ---------------------------------------------------------------------------
# Signal / rule engine (spec §7)
# ---------------------------------------------------------------------------

CROSS_NONE, CROSS_GOLDEN, CROSS_DEATH = "none", "golden", "death"


def _direction(a: float, b: float) -> str:
    return "above" if a > b else ("below" if a < b else "at")


def cross_state(short: float, long: float) -> str:
    """Golden = MA50 above MA200; Death = MA50 below MA200; else none (equal)."""
    if short > long:
        return CROSS_GOLDEN
    if short < long:
        return CROSS_DEATH
    return CROSS_NONE


def stage_for(confirmed_days_ago: int | None) -> str:
    """Spec §7.2 staging of a detected cross."""
    if confirmed_days_ago is None:
        return "none"
    if confirmed_days_ago <= EARLY_DAYS:
        return "early"
    if confirmed_days_ago <= MATURED_DAYS:
        return "confirmed"
    return "matured"


def _cross_age(bars: Sequence[Bar], period_a: int, period_b: int) -> tuple[str, int | None]:
    """Return (cross_state, days_since_flip). Walks bars backwards to find the
    last day the ordering of period_a vs period_b flipped.

    Only uses periods that fit available history; if a period lacks data,
    falls back to the shorter comparison that is computable.
    """
    closes = [b.close for b in bars]
    n = len(closes)
    # longest period we can compute from this history
    longest = max(period_a, period_b)
    if n < longest + 1:
        # not enough data for the classic pair — return none
        return CROSS_NONE, None
    state = cross_state(_sma(closes, period_a) or 0.0, _sma(closes, period_b) or 0.0)
    age = 0
    for i in range(n - longest, 0, -1):
        window = closes[: i + longest]
        sa = _sma(window[-period_a:], period_a)
        sb = _sma(window[-period_b:], period_b)
        if sa is None or sb is None:
            break
        s = cross_state(sa, sb)
        if s != state:
            return state, age
        age += 1
    return state, age


def short_alignment(closes: Sequence[float]) -> str:
    """Spec §7 — pattern 4: price vs 7/14/30. above-all=strong bullish,
    below-all=strong bearish, else mixed."""
    n = len(closes)
    if n < 30:
        return "mixed"
    today = closes[-1]
    up = down = 0
    for period in (7, 14, 30):
        ma = _sma(closes, period)
        if ma is None:
            continue
        if today > ma:
            up += 1
        elif today < ma:
            down += 1
    if up == 3:
        return "strong_bullish"
    if down == 3:
        return "strong_bearish"
    if up > down:
        return "bullish"
    if down > up:
        return "bearish"
    return "mixed"


def detect_patterns(bars: Sequence[Bar]):
    """Detect the configured pattern set (spec §7) for one instrument.
    Returns a list of dicts describing each detected pattern.
    """
    closes = [b.close for b in bars]
    if not closes:
        return []
    today = closes[-1]
    ma50 = _sma(closes, 50)
    ma200 = _sma(closes, 200)
    results = []

    # 1/2. Golden & Death cross (50/200)
    cross, age = _cross_age(bars, CROSS_SHORT, CROSS_LONG) if ma200 else (CROSS_NONE, None)
    crossed_at = None
    if cross != CROSS_NONE and age is not None and len(bars) > 0:
        idx = max(0, len(bars) - 1 - age)
        crossed_at = bars[idx].date
    results.append({
        "name": "Golden Cross" if cross == CROSS_GOLDEN else "Death Cross" if cross == CROSS_DEATH else "No 50/200 cross",
        "state": cross,
        "age": age,
        "stage": stage_for(age) if cross != CROSS_NONE else "none",
        "crossed_at": crossed_at,
        "kind": "cross",
    })

    # 3. price vs MA50
    if ma50 is not None:
        state = "above" if today > ma50 else "below" if today < ma50 else "at"
        results.append({"name": "Price vs 50d", "state": state, "kind": "position", "age": None, "stage": "none", "crossed_at": None})

    # 4. short-term alignment
    align = short_alignment(closes)
    results.append({"name": "Short-term (7/14/30)", "state": align, "kind": "alignment", "age": None, "stage": "none", "crossed_at": None})

    return results


def slice_bars_for_range(bars: Sequence[Bar], time_range: str) -> list[Bar]:
    """Return the trailing `bars` that fall within a display time range
    (spec §10.3). Unknown ranges fall back to 1Y. Clamped to available history."""
    days = RANGE_DAYS.get(time_range, RANGE_DAYS["1Y"])
    # a range of N trading days ≈ enough bars; take the tail of the series
    n = min(len(bars), days)
    return list(bars[-n:] if n else bars)


def sparkline(closes: Sequence[float], width: int = 40) -> str:
    """Compact unicode sparkline over `closes`, scaled to `width` columns.
    Returns a string of spark glyphs (low→high). Empty if no data."""
    if not closes or width < 1:
        return ""
    lo, hi = min(closes), max(closes)
    span = (hi - lo) or 1.0
    # sample `width` points spread across the series, oldest -> newest (left->right)
    total = len(closes)
    step = (total - 1) / max(1, width - 1) if width > 1 else 0.0
    out = []
    for k in range(width):
        i = min(int(round(k * step)), total - 1)
        v = closes[i]
        frac = (v - lo) / span
        idx = min(int(frac * (len(SPARK_CHARS) - 1)), len(SPARK_CHARS) - 1)
        out.append(SPARK_CHARS[idx])
    return "".join(out)



def action_prompt(cross: str, stage: str, short_alignment: str) -> str:
    """Spec §7.4 rule-based, non-advice action text."""
    if cross == CROSS_GOLDEN:
        return {
            "early": "Trend turning bullish — monitor for confirmation.",
            "confirmed": "Bullish trend established — consider accumulation.",
            "matured": "Bullish trend maturing — consider partial profit-taking.",
        }.get(stage, "Bullish trend.")
    if cross == CROSS_DEATH:
        return {
            "early": "Trend turning bearish — monitor for confirmation.",
            "confirmed": "Bearish trend — consider reducing exposure.",
            "matured": "Down-trend maturing — watch for reversal signs.",
        }.get(stage, "Bearish trend.")
    return {
        "above": "No 50/200 cross. Short-term bullish.",
        "below": "No 50/200 cross. Short-term bearish.",
        "at": "No 50/200 cross. Short-term flat.",
    }.get(short_alignment, "No 50/200 cross.")
