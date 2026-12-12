"""Tests for data-source adapters (yfinance is mocked — no network)."""

import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from crosswatch.data import Bar, MockSource
from crosswatch.sources import YfinanceSource


class TestMockSource(unittest.TestCase):
    def test_deterministic_per_ticker(self):
        src = MockSource(days=20)
        a = src.get_daily_close("X")
        b = src.get_daily_close("X")
        self.assertEqual([x.close for x in a], [x.close for x in b])

    def test_weekdays_only(self):
        src = MockSource(days=20)
        for bar in src.get_daily_close("^GSPC"):
            self.assertLess(bar.date.weekday(), 5)

    def test_sufficient_history(self):
        src = MockSource()
        bars = src.get_daily_close("^GSPC", min_days=210)
        self.assertGreaterEqual(len(bars), 210)

    def test_different_tickers_differ(self):
        src = MockSource(days=20)
        a = src.get_daily_close("^GSPC")
        b = src.get_daily_close("^FTSE")
        self.assertNotEqual([x.close for x in a], [x.close for x in b])


class _Loc:
    """Supports df.loc[idx, 'Close'] access."""

    def __init__(self, parent):
        self.parent = parent

    def __getitem__(self, key):
        idx, col = key
        i = self.parent.index.index(idx)
        return self.parent.closes[i]


class _FakeHistory:
    """Minimal stand-in for a yfinance DataFrame: .index + .loc[idx, 'Close']"""

    def __init__(self, closes=None):
        if closes is None:
            n = 250
            closes = [100 + (i * 100 / (n - 1)) for i in range(n)]
        self.closes = closes
        import datetime
        start = datetime.datetime.combine(date.today(), datetime.time())\
            - datetime.timedelta(days=len(closes))
        self.index = [start + datetime.timedelta(days=i) for i in range(len(closes))]

    @property
    def empty(self):
        return len(self.closes) == 0

    @property
    def loc(self):
        return _Loc(self)


class TestYfinanceSource(unittest.TestCase):
    def test_parses_bars(self):
        fake = mock.MagicMock()
        fake.Ticker.return_value.history.return_value = _FakeHistory()
        with mock.patch.dict("sys.modules", {"yfinance": fake}):
            src = YfinanceSource()
            bars = src.get_daily_close("^GSPC")
        self.assertGreaterEqual(len(bars), 250)
        self.assertAlmostEqual(bars[-1].close, 200.0, places=1)
        self.assertAlmostEqual(bars[0].close, 100.0, places=1)

    def test_empty_data_raises(self):
        fake = mock.MagicMock()
        fake.Ticker.return_value.history.return_value = _FakeHistory(closes=[])
        with mock.patch.dict("sys.modules", {"yfinance": fake}):
            with self.assertRaises(RuntimeError):
                YfinanceSource().get_daily_close("^GSPC")

    def test_network_error_raises(self):
        fake = mock.MagicMock()
        fake.Ticker.return_value.history.side_effect = Exception("boom")
        with mock.patch.dict("sys.modules", {"yfinance": fake}):
            with self.assertRaises(RuntimeError):
                YfinanceSource().get_daily_close("^GSPC")

    def test_missing_dependency_raises(self):
        # Force an ImportError regardless of whether yfinance is installed:
        # a None entry in sys.modules makes `import yfinance` raise ImportError.
        with mock.patch.dict(sys.modules, {"yfinance": None}):
            with self.assertRaises(RuntimeError):
                YfinanceSource().get_daily_close("^GSPC")


if __name__ == "__main__":
    unittest.main()
