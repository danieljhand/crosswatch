"""Textual app headless tests: mounts, renders panels, navigates.

Uses MockSource (no network) and a temp Storage/Config. `run_test` runs the
Textual message loop headlessly so these need no real terminal.
"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from crosswatch.data import MockSource
from crosswatch.storage import Storage
import crosswatch.storage as storage_mod
from crosswatch.app import CrosswatchApp, Panel, SelectionScreen

from textual.widgets import SelectionList


class FailingSource:
    """Simulates an unavailable real source (network down, yfinance errors)."""
    is_mock = False

    def get_daily_close(self, ticker, min_days=210):
        raise RuntimeError(f"failed to fetch {ticker}: network down")


class TestCrosswatchApp(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.dir.name) / "t.db")
        self.orig_cfg = storage_mod.CONFIG_PATH
        storage_mod.CONFIG_PATH = Path(self.dir.name) / "config.json"
        with open(storage_mod.CONFIG_PATH, "w") as f:
            f.write('{"selected_tickers":["^GSPC","^FTSE"],"time_range":"1Y"}')

    def tearDown(self):
        self.storage.close()
        storage_mod.CONFIG_PATH = self.orig_cfg
        self.dir.cleanup()

    async def _make_app(self):
        return CrosswatchApp(source=MockSource(days=300), storage=self.storage)

    async def test_panels_render_with_data(self):
        app = await self._make_app()
        async with app.run_test() as pilot:
            await pilot.pause()
            panels = app.query(Panel)
            self.assertEqual(len(panels), 2)
            for p in panels:
                self.assertGreater(len(p.data), 0)
            # first panel render contains the ticker and price formatting
            rendered = str(list(panels)[0].render())
            self.assertIn("^GSPC", rendered)
            self.assertIn("S&P 500", rendered)

    async def test_empty_selection_shows_prompt(self):
        with open(storage_mod.CONFIG_PATH, "w") as f:
            f.write('{"selected_tickers":[],"time_range":"1Y"}')
        app = await self._make_app()
        async with app.run_test() as pilot:
            await pilot.pause()
            panels = app.query(Panel)
            self.assertEqual(len(panels), 0)
            # the empty prompt is mounted as a Static widget
            from textual.widgets import Static
            self.assertIsNotNone(app.query_one("#empty", Static))
            self.assertIn("No instruments selected",
                          str(app.query_one("#empty", Static).render()))

    async def test_cycle_range_on_focused_panel(self):
        from crosswatch.indicators import TIME_RANGES
        app = await self._make_app()
        async with app.run_test() as pilot:
            await pilot.pause()
            first = list(app.query(Panel))[0]
            first.focus()
            await pilot.pause()
            before = first.time_range
            await pilot.press("t")
            await pilot.pause()
            nxt = TIME_RANGES[(TIME_RANGES.index(before) + 1) % len(TIME_RANGES)]
            self.assertEqual(first.time_range, nxt)

    async def test_refresh_sets_status(self):
        app = await self._make_app()
        async with app.run_test() as pilot:
            await pilot.pause()
            self.storage.mark_fetched("^GSPC")
            await pilot.press("r")
            await pilot.pause()
            status = app.query_one("#status")
            self.assertIn("gated", str(status.render()))

    async def test_force_refresh_updates_status(self):
        app = await self._make_app()
        async with app.run_test() as pilot:
            await pilot.pause()
            self.storage.mark_fetched("^GSPC")
            await pilot.press("shift+r")
            await pilot.pause()
            status = app.query_one("#status")
            self.assertIn("refreshed", str(status.render()))
            self.assertIn("✔ OK", str(status.render()))

    async def test_unavailable_data_shows_no_dummy_values(self):
        """When the real source fails, panels show DATA UNAVAILABLE — never
        fake numbers (regression: silent MockSource fallback)."""
        app = CrosswatchApp(source=FailingSource(), storage=self.storage)
        async with app.run_test() as pilot:
            await pilot.pause()
            panels = app.query(Panel)
            self.assertEqual(len(panels), 2)
            for p in panels:
                rendered = str(p.render())
                self.assertIn("DATA UNAVAILABLE", rendered)
                # no numeric price or MA table should be rendered
                self.assertNotIn(",", rendered.replace("DATA UNAVAILABLE", ""))
            status = str(app.query_one("#status").render())
            self.assertIn("failed to load", status)

    async def test_demo_mode_badge_when_mock_source(self):
        app = CrosswatchApp(source=MockSource(days=300), storage=self.storage)
        async with app.run_test() as pilot:
            await pilot.pause()
            self.assertIn("DEMO MODE", str(app.query_one("#status").render()))
            rendered = str(list(app.query(Panel))[0].render())
            self.assertIn("DEMO DATA", rendered)

    async def test_selection_screen_lists_universe_and_preselects(self):
        app = await self._make_app()
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("e")
            await pilot.pause()
            sel_screen = [s for s in app.screen_stack if isinstance(s, SelectionScreen)]
            self.assertEqual(len(sel_screen), 1)
            sc = sel_screen[0]
            w = sc.query_one(SelectionList)
            options = [str(o.prompt) for o in w.options]
            self.assertIn("NVIDIA  (NVDA)", options)     # universe entry
            self.assertIn("S&P 500  (^GSPC)", options)
            self.assertIn("Gold  (GC=F)", options)       # commodities included
            self.assertIn("── Indices ──", options)      # category section header
            self.assertIn("^GSPC", w.selected)          # pre-selected persisted
            # Enter confirms (closes) the screen instead of toggling
            await pilot.press("enter")
            await pilot.pause()
            self.assertNotIn(SelectionScreen, [type(s) for s in app.screen_stack])

    async def test_space_toggles_option_on_selection_screen(self):
        app = await self._make_app()
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("e")
            await pilot.pause()
            from crosswatch.app import IndexSelectionList
            sc = [s for s in app.screen_stack if isinstance(s, SelectionScreen)][0]
            w = sc.query_one(IndexSelectionList)
            # the search box has focus on open; arrow down moves into the list
            await pilot.press("down")
            await pilot.pause()
            before = list(w.selected)
            await pilot.press("space")   # toggle the highlighted option
            await pilot.pause()
            self.assertNotEqual(list(w.selected), before)

    async def test_search_input_filters_universe(self):
        from crosswatch.app import IndexSelectionList
        app = await self._make_app()
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("e")
            await pilot.pause()
            sc = [s for s in app.screen_stack if isinstance(s, SelectionScreen)][0]
            sel = sc.query_one(IndexSelectionList)
            search = sc.query_one("#search")
            # type "gold" -> only Gold matches
            search.value = "gold"
            await pilot.pause()
            prompts = [str(o.prompt) for o in sel.options
                       if not str(o.value).startswith("__hdr_")]
            self.assertIn("Gold  (GC=F)", prompts)
            self.assertNotIn("Silver  (SI=F)", prompts)
            self.assertNotIn("S&P 500  (^GSPC)", prompts)
            # selection survives filtering (screen-level list keeps hidden picks)
            self.assertIn("^GSPC", sc.selected)
            # clear -> full universe returns
            search.value = ""
            await pilot.pause()
            prompts = [str(o.prompt) for o in sel.options
                       if not str(o.value).startswith("__hdr_")]
            self.assertGreater(len(prompts), 10)

    async def test_universe_categories(self):
        from crosswatch.data import universe_sorted, matches_filter
        uni = universe_sorted()
        cats = {i.category for i in uni}
        self.assertEqual(cats, {"index", "stock", "commodity", "crypto"})
        # categories come back in canonical order
        order = [i.category for i in uni]
        self.assertEqual(order, sorted(order, key=["index", "stock",
                         "commodity", "crypto"].index))
        self.assertTrue(matches_filter(uni[0], ""))

    async def test_definitions_screen_opens_with_d(self):
        from crosswatch.app import DefinitionsScreen
        app = await self._make_app()
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("d")
            await pilot.pause()
            def_screens = [s for s in app.screen_stack
                           if isinstance(s, DefinitionsScreen)]
            self.assertEqual(len(def_screens), 1)
            text = str(def_screens[0].query_one("Label").render())
            self.assertIn("Golden Cross", text)
            self.assertIn("Death Cross", text)
            await pilot.press("escape")
            await pilot.pause()
            self.assertEqual(
                len([s for s in app.screen_stack
                     if isinstance(s, DefinitionsScreen)]), 0)


if __name__ == "__main__":
    unittest.main()
