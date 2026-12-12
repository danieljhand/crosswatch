"""Tests for the persistence layer (SQLite + JSON config)."""

import json
import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from crosswatch.data import Bar
from crosswatch.storage import Storage, load_config, save_config

import crosswatch.storage as storage_mod


class TestStorageBars(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.db = Path(self.dir.name) / "t.db"
        self.st = Storage(self.db)

    def tearDown(self):
        self.st.close()
        self.dir.cleanup()

    def test_store_and_load_roundtrip(self):
        bars = [Bar(date=date(2026, 1, i + 1), close=i * 1.5) for i in range(5)]
        self.st.store_bars("^GSPC", bars)
        loaded = self.st.load_bars("^GSPC")
        self.assertEqual(len(loaded), 5)
        self.assertEqual(loaded[0].date, bars[0].date)
        self.assertEqual(loaded[-1].close, bars[-1].close)

    def test_has_bars(self):
        self.assertFalse(self.st.has_bars("^FTSE"))
        self.st.store_bars("^FTSE", [Bar(date=date(2026, 1, 1), close=1.0)])
        self.assertTrue(self.st.has_bars("^FTSE"))

    def test_ma_roundtrip(self):
        self.st.store_ma("^IXIC", date(2026, 2, 1), 100.0, [])
        res = self.st.load_latest_ma("^IXIC")
        self.assertIsNotNone(res)
        self.assertEqual(res["price"], 100.0)
        self.assertEqual(res["date"], "2026-02-01")


class TestFetchGate(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.st = Storage(Path(self.dir.name) / "t.db")

    def tearDown(self):
        self.st.close()
        self.dir.cleanup()

    def test_needs_fetch_when_never_fetched(self):
        self.assertTrue(self.st.needs_fetch("^GSPC"))

    def test_no_refetch_same_day(self):
        self.st.mark_fetched("^GSPC")
        self.assertFalse(self.st.needs_fetch("^GSPC"))

    def test_refetch_next_day(self):
        self.st.mark_fetched("^GSPC", date.today() - timedelta(days=1))
        self.assertTrue(self.st.needs_fetch("^GSPC"))

    def test_last_fetched_none_when_absent(self):
        self.assertIsNone(self.st.last_fetched("^N225"))


class TestConfig(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.orig = storage_mod.CONFIG_PATH
        storage_mod.CONFIG_PATH = Path(self.dir.name) / "config.json"

    def tearDown(self):
        storage_mod.CONFIG_PATH = self.orig
        self.dir.cleanup()

    def test_default_config_when_missing(self):
        cfg = load_config()
        self.assertEqual(cfg["selected_tickers"], [])
        self.assertEqual(cfg["time_range"], "1Y")

    def test_roundtrip(self):
        save_config({"selected_tickers": ["^GSPC", "^FTSE"], "time_range": "3M"})
        cfg = load_config()
        self.assertEqual(cfg["selected_tickers"], ["^GSPC", "^FTSE"])
        self.assertEqual(cfg["time_range"], "3M")


if __name__ == "__main__":
    unittest.main()
