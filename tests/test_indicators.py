"""Unit tests for the indicator/rule engine (pure logic — no I/O)."""

from datetime import date, timedelta
import unittest

from crosswatch.data import Bar, MockSource
from crosswatch.indicators import (
    compute_ma_set,
    compute_ma,
    cross_state,
    detect_patterns,
    short_alignment,
    stage_for,
    slice_bars_for_range,
    sparkline,
    RANGE_DAYS,
    CROSS_GOLDEN,
    CROSS_DEATH,
    CROSS_NONE,
)


def make_bars(closes):
    start = date(2026, 1, 1)
    return [Bar(date=start + timedelta(days=i), close=c) for i, c in enumerate(closes)]


class TestMovingAverage(unittest.TestCase):
    def test_known_sma(self):
        closes = [1, 2, 3, 4, 5, 6]  # 6 bars; MA5 over last 5 = (2+3+4+5+6)/5 = 4
        bars = make_bars(closes)
        ma = compute_ma([b.close for b in bars], 5, 6)
        self.assertIsNotNone(ma)
        self.assertAlmostEqual(ma.value, 4.0, places=2)
        # previous day's MA5 over [1..5] = 3.0 -> rising
        self.assertAlmostEqual(ma.prev, 3.0, places=2)

    def test_insufficient_history(self):
        self.assertIsNone(compute_ma([1, 2, 3], 5, 3))

    def test_trend_direction(self):
        closes = [1, 2, 3, 4, 5, 6]  # rising -> MA should be rising
        ma = compute_ma([b.close for b in make_bars(closes)], 5, 6)
        self.assertGreater(ma.value, ma.prev)


class TestCross(unittest.TestCase):
    def test_golden_when_short_above(self):
        self.assertEqual(cross_state(101, 100), CROSS_GOLDEN)

    def test_death_when_short_below(self):
        self.assertEqual(cross_state(99, 100), CROSS_DEATH)

    def test_none_when_equal(self):
        self.assertEqual(cross_state(100, 100), CROSS_NONE)


class TestPatterns(unittest.TestCase):
    def test_rising_series_yields_bullish(self):
        closes = [100 + i for i in range(300)]
        bars = make_bars(closes)
        pats = detect_patterns(bars)
        states = {p["name"]: p["state"] for p in pats}
        self.assertIn("Golden Cross", states)
        self.assertEqual(states["Price vs 50d"], "above")
        self.assertEqual(states["Short-term (7/14/30)"], "strong_bullish")

    def test_falling_series_yields_bearish(self):
        closes = [400 - i for i in range(300)]
        bars = make_bars(closes)
        pats = detect_patterns(bars)
        states = {p["name"]: p["state"] for p in pats}
        self.assertIn("Death Cross", states)
        self.assertEqual(states["Short-term (7/14/30)"], "strong_bearish")

    def test_staging(self):
        self.assertEqual(stage_for(None), "none")
        self.assertEqual(stage_for(2), "early")
        self.assertEqual(stage_for(20), "confirmed")
        self.assertEqual(stage_for(60), "matured")


class TestMockSource(unittest.TestCase):
    def test_deterministic_per_ticker(self):
        src = MockSource(days=20)
        a1 = src.get_daily_close("X")
        a2 = src.get_daily_close("X")
        self.assertEqual([b.close for b in a1], [b.close for b in a2])

    def test_enough_history(self):
        src = MockSource()
        bars = src.get_daily_close("^GSPC", min_days=210)
        self.assertGreaterEqual(len(bars), 210)


class TestRangeSlicing(unittest.TestCase):
    def test_3m_keeps_tail_only(self):
        bars = make_bars(list(range(200)))
        sliced = slice_bars_for_range(bars, "3M")
        self.assertEqual(len(sliced), 63)
        self.assertEqual(sliced[0].close, 200 - 63)  # tail begins at 137

    def test_1y_default(self):
        bars = make_bars(list(range(300)))
        sliced = slice_bars_for_range(bars, "1Y")
        self.assertEqual(len(sliced), 252)

    def test_unknown_range_falls_back_to_1y(self):
        bars = make_bars(list(range(100)))
        sliced = slice_bars_for_range(bars, "bogus")
        self.assertEqual(len(sliced), min(100, RANGE_DAYS["1Y"]))

    def test_short_history_clamped(self):
        bars = make_bars(list(range(10)))
        sliced = slice_bars_for_range(bars, "5Y")
        self.assertEqual(len(sliced), 10)


class TestSparkline(unittest.TestCase):
    def test_empty_returns_blank(self):
        self.assertEqual(sparkline([]), "")
        self.assertEqual(sparkline([], 10), "")

    def test_all_same_uses_lowest_glyph(self):
        s = sparkline([5, 5, 5, 5], width=4)
        self.assertEqual(len(s), 4)
        # every glyph is the 'low' char
        self.assertTrue(all(c == "▁" for c in s))

    def test_rising_glyphs(self):
        s = sparkline([0, 1, 2, 3, 4, 5, 6, 7, 8], width=8)
        # monotonic rise should not end at the lowest glyph
        self.assertEqual(s[0], "▁")
        self.assertIn("█", s)  # peak maps near top

    def test_width_respected(self):
        s = sparkline(list(range(50)), width=10)
        self.assertLessEqual(len(s), 10)


class TestCrossDate(unittest.TestCase):
    def test_crossed_at_present_for_cross(self):
        closes = [100 + i * 0.2 for i in range(300)]  # rising -> golden
        pats = detect_patterns(make_bars(closes))
        cross = next(p for p in pats if p["kind"] == "cross")
        self.assertEqual(cross["state"], CROSS_GOLDEN)
        self.assertIsNotNone(cross["crossed_at"])

    def test_crossed_at_none_without_cross(self):
        closes = [100 + i * 0.2 for i in range(300)]
        pats = detect_patterns(make_bars(closes))
        # force a 'none' cross by making short==long trend not crossed
        flat = make_bars([100.0] * 300)
        flat_pats = detect_patterns(flat)
        cross = next(p for p in flat_pats if p["kind"] == "cross")
        self.assertEqual(cross["state"], CROSS_NONE)
        self.assertIsNone(cross["crossed_at"])


if __name__ == "__main__":
    unittest.main()
