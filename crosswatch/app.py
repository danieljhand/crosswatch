"""Crosswatch TUI — dashboard, instrument selection, help & definitions.

Built on Textual. Reuses the domain, indicator and persistence modules
unchanged. Run with `./run.py` or `python -m crosswatch.app`.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Iterable

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual import work
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Footer, Header, Input, Label, Static, SelectionList

from .sources import SearchResult, search_yahoo

from .data import (MockSource, CATEGORY_LABELS, universe_sorted, matches_filter,
                   Bar, instrument_for, register_custom_names)
from .indicators import (
    TIME_RANGES,
    compute_ma_set,
    detect_patterns,
    action_prompt,
    slice_bars_for_range,
)
from .logs import log
from .sources import YfinanceSource
from .storage import Storage, load_config, save_config

GREEN = "green"
RED = "red"
YELLOW = "yellow"


import os


def _default_source():
    """Real yfinance source by default; demo mock only under explicit opt-in.

    Never silently degrade to mock data: if real data is unavailable the panels
    show a clear "data unavailable" state instead of fake numbers. Set
    CROSSWATCH_MOCK=1 for offline development/testing (clearly labelled DEMO).
    """
    if os.environ.get("CROSSWATCH_MOCK") == "1":
        log.warning("CROSSWATCH_MOCK=1: using offline MOCK data (not real prices)")
        return MockSource()
    return YfinanceSource()


# ---------------------------------------------------------------------------
# Panel widget — one index
# ---------------------------------------------------------------------------

class Panel(Static):
    """A single instrument panel: header, sparkline, MA table, signals, action."""

    can_focus = True

    def __init__(self, ticker: str, **kwargs) -> None:
        super().__init__(**kwargs)
        self.ticker = ticker
        self.inst = instrument_for(ticker)
        self.time_range = "1Y"
        self.data: list[Bar] = []
        #: None = ok; non-None = fetch error message to display instead of data
        self.error: str | None = None
        #: True when the data came from MockSource (shown with a DEMO badge)
        self.demo: bool = False

    def set_data(self, bars: list[Bar]) -> None:
        self.data = bars

    def set_error(self, error: str | None) -> None:
        self.error = error

    def set_range(self, time_range: str) -> None:
        self.time_range = time_range

    def render(self) -> str:
        bars = self.data
        if not bars:
            reason = self.error or "no data cached and no live data available"
            return (f"[bold]{self.inst}[/bold]\n"
                    f"  [red bold]DATA UNAVAILABLE[/red bold]\n"
                    f"  [dim]{reason}[/dim]\n"
                    f"  [dim]No dummy values are shown for this ticker.[/dim]")
        try:
            return self._render_with_data(bars)
        except Exception as exc:  # defensive: never crash the TUI on bad data
            log.error("%s: panel render failed: %s", self.ticker, exc)
            return (f"[bold]{self.inst}[/bold]\n"
                    f"  [red bold]RENDER ERROR[/red bold]\n"
                    f"  [dim]{exc}[/dim]")

    def _render_with_data(self, bars: list[Bar]) -> str:
        view = slice_bars_for_range(bars, self.time_range)
        closes = [b.close for b in view]
        price = closes[-1]
        prev = closes[-2] if len(closes) > 1 else price
        change = (price - prev) / prev * 100 if prev else 0.0
        as_of = bars[-1].date
        color = GREEN if change >= 0 else RED
        arrow = "▲" if change >= 0 else "▼"

        maset = compute_ma_set(bars)
        points = maset.points if maset is not None else ()
        patterns = detect_patterns(bars)

        lines = [f"[bold]{self.inst.ticker} {self.inst.name}[/bold]"]
        lines.append(
            f"[{color}]{price:,.2f}[/{color}] {arrow} {abs(change):.2f}%"
            f"  (data {as_of})  [range {self.time_range}]"
        )
        if self.demo:
            lines.append("  [bold yellow]⚠ DEMO DATA — offline mock, not real prices[/bold yellow]")

        for p in points:
            trend = "▲" if p.value > p.prev else "▼" if p.value < p.prev else "–"
            vcolor = GREEN if p.price_vs_ma == "above" else \
                     RED if p.price_vs_ma == "below" else YELLOW
            lines.append(
                f"  [dim]{p.period:>3}d[/dim]  {p.value:>10,.2f}  {trend}"
                f"  [{vcolor}]{p.price_vs_ma:>7}[/{vcolor}]"
            )

        cross_pat = next((p for p in patterns if p["kind"] == "cross"), None)
        short_align = next((p["state"] for p in patterns if p["kind"] == "alignment"), "mixed")
        for pat in patterns:
            state = pat["state"]
            if pat["kind"] == "cross" and state not in ("golden", "death"):
                continue
            pcolor = GREEN if state in ("golden", "above", "strong_bullish", "bullish") else \
                     RED if state in ("death", "below", "strong_bearish", "bearish") else YELLOW
            seg = f"  ◉ {pat['name']:<18} [{pcolor}]{state:<14}[/{pcolor}]"
            if pat.get("age") is not None:
                seg += f" [dim]({pat['stage']})[/dim]"
            lines.append(seg)

        if cross_pat is not None:
            action = action_prompt(cross_pat["state"], cross_pat["stage"], short_align)
            lines.append(f"  [yellow]ACTION:[/yellow] {action}")

        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Selection screen (modal)
# ---------------------------------------------------------------------------

class IndexSelectionList(SelectionList):
    """SelectionList where Enter *confirms* (closes the screen) instead of
    toggling like Space. OptionList's built-in `enter -> select` binding
    would otherwise swallow the key before the screen sees it."""

    BINDINGS = [
        Binding("enter", "done", "Done", priority=True),
    ]

    def action_done(self) -> None:
        self.app.pop_screen()


class SelectionScreen(Screen):
    """Modal list of the universe with live search + toggle.

    A text `Input` at the top live-filters the list (ticker, name or
    category substring, e.g. "gold", "nas", "commodity"). The list is
    grouped by category with dim section headers. Arrows move the cursor,
    space toggles, enter/esc confirm. Selections persist across filtering.
    """

    BINDINGS = [
        Binding("escape", "dismiss", "Done"),
    ]

    def __init__(self, selected: list[str], **kwargs) -> None:
        super().__init__(**kwargs)
        self.selected = selected
        self._query = ""
        self._yahoo_results: list[SearchResult] = []
        self._yahoo_status = ""

    def compose(self) -> ComposeResult:
        yield Label(
            "[bold]Edit tracked instruments  "
            "(type to search · Enter = Yahoo-wide search · ↑↓ move · "
            "space toggle · esc done)[/bold]", id="sel-header"
        )
        yield Input(placeholder="Search ticker, name or category…  (Enter: "
                    "search all of Yahoo Finance)", id="search")
        yield Label("", id="yahoo-status")
        yield IndexSelectionList(id="sel")

    def on_mount(self) -> None:
        self._populate()
        self.query_one("#search", Input).focus()

    def _populate(self) -> None:
        """Rebuild the list for the current query, preserving selection."""
        sel = self.query_one("#sel", IndexSelectionList)
        sel.clear_options()
        options: list[tuple[str, str, bool]] = []
        shown: set[str] = set()
        shown_categories: set[str] = set()
        for inst in universe_sorted():
            if not matches_filter(inst, self._query):
                continue
            if inst.category not in shown_categories:
                shown_categories.add(inst.category)
                options.append((f"── {CATEGORY_LABELS.get(inst.category, inst.category)} ──",
                                f"__hdr_{inst.category}__", False))
            shown.add(inst.ticker)
            options.append((f"{inst.name}  ({inst.ticker})",
                            inst.ticker, inst.ticker in self.selected))
        # Yahoo-wide search results for the current query, if any
        if self._yahoo_results:
            options.append(("── Yahoo search results ──", "__hdr_yahoo__", False))
            for res in self._yahoo_results:
                if res.symbol in shown:
                    continue
                options.append((f"{res}  [{res.quote_type.title()}]",
                                res.symbol, res.symbol in self.selected))
        sel.add_options(options)
        # disable the section headers so the cursor skips them entirely
        first_enabled = None
        for idx, (_prompt, value, _initial) in enumerate(options):
            if str(value).startswith("__hdr_"):
                sel.disable_option_at_index(idx)
            elif first_enabled is None:
                first_enabled = idx
        if sel.highlighted is None and first_enabled is not None:
            sel.highlighted = first_enabled
        try:
            header = self.query_one("#sel-header", Label)
            header.update(
                f"[bold]Edit tracked instruments[/bold]  ·  "
                f"[dim]{len(self.selected)} selected[/dim]  "
                f"(type to search · Enter = Yahoo search · esc done)")
            self.query_one("#yahoo-status", Label).update(
                f"[dim]{self._yahoo_status}[/dim]" if self._yahoo_status else "")
        except Exception:
            pass

    @work(thread=True, exclusive=True, group="yahoo-search")
    def _yahoo_search_worker(self, query: str) -> None:
        try:
            results = search_yahoo(query)
            err: str | None = None
        except Exception as exc:
            results, err = [], str(exc)
        self.app.call_from_thread(self._apply_yahoo_results, query, results, err)

    def _apply_yahoo_results(self, query: str, results: list[SearchResult],
                             err: str | None) -> None:
        # the screen may have been closed while the worker ran — drop stale
        # callbacks instead of touching a removed widget tree
        if not isinstance(self.app.current_screen, SelectionScreen):
            return
        if self._query != query:      # user typed on; stale response
            return
        self._yahoo_results = results
        if err:
            self._yahoo_status = f"Yahoo search failed: {err}"
        elif not results:
            self._yahoo_status = f"Yahoo: no results for {query!r}"
        else:
            self._yahoo_status = (f"Yahoo: {len(results)} result(s) for {query!r} "
                                  "— space to toggle, esc when done")
        self._populate()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        # Enter in the search box runs a Yahoo-wide search (the local list
        # already filters live as you type); results appear below.
        query = event.value.strip()
        if not query:
            self.app.pop_screen()
            return
        self._yahoo_results = []
        self._yahoo_status = f"Searching Yahoo for {query!r}…"
        self._populate()
        self._yahoo_search_worker(query)

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "search":
            self._query = event.value.strip()
            self._yahoo_results = []
            self._yahoo_status = ""
            self._populate()

    def on_key(self, event) -> None:
        # Down from the search box jumps into the list; Esc in the box
        # confirms and closes.
        if event.key == "down" and self.focused is self.query_one("#search", Input):
            sel = self.query_one("#sel", IndexSelectionList)
            sel.focus()
            sel.action_cursor_down()
            event.stop()
        elif event.key == "up" and isinstance(self.focused, IndexSelectionList) \
                and self.focused.highlighted == 0:
            self.query_one("#search", Input).focus()
            event.stop()

    def on_selection_list_selected_changed(self, event: SelectionList.SelectedChanged) -> None:
        wl = event.selection_list
        widget_selected = [v for v in wl.selected
                           if not str(v).startswith("__hdr_")]
        # SelectionList.selected only reflects currently VISIBLE options, so
        # merge as a diff against self.selected — otherwise filtering the list
        # would silently drop all hidden selections on the next change.
        shown = {o.value for o in wl.options
                 if not str(o.value).startswith("__hdr_")}
        prev = self.selected
        added = [v for v in widget_selected if v not in prev]
        removed = {v for v in prev if v in shown and v not in widget_selected}
        self.selected = [v for v in prev if v not in removed] + added
        # persist back to the app — merge into the app config rather than
        # replacing the whole file (a previous version clobbered it, resetting
        # time_range to a hardcoded "1Y" on every toggle)
        cfg = dict(self.app.config)
        cfg["selected_tickers"] = self.selected
        cfg["custom_names"] = self._remember_custom_names(added)
        self.app.config = cfg
        # persistence happens once in _sync_selection — no double write here
        self.app._sync_selection(self.selected)

    def _remember_custom_names(self, added: list[str]) -> dict[str, str]:
        """Return the updated custom-name map, registering new names."""
        names = dict(self.app.config.get("custom_names", {}))
        for res in self._yahoo_results:
            if res.symbol in added and res.name:
                names[res.symbol] = res.name
                log.info("custom ticker %s: name=%s", res.symbol, res.name)
        register_custom_names(names)
        return names

    def action_dismiss(self) -> None:
        self.app.pop_screen()


# ---------------------------------------------------------------------------
# Help screen (modal)
# ---------------------------------------------------------------------------

class HelpScreen(Screen):
    BINDINGS = [Binding("escape", "dismiss", "Close"), Binding("q", "dismiss", "Close")]

    def compose(self) -> ComposeResult:
        yield Label(
            "[bold]Crosswatch — keys[/bold]\n"
            "\n"
            "  ← → ↑ ↓ / Tab   move between panels\n"
            "  space            toggle (edit-selection screen)\n"
            "  e                edit tracked instruments\n"
            "                   (live filter; Enter = Yahoo-wide search)\n"
            "  r / R            refresh (R = force, bypasses once-per-day gate)\n"
            "  t                cycle focused panel time range (3M/6M/1Y/5Y)\n"
            "  d                definitions of the signals\n"
            "  ?/F1             this help\n"
            "  q / ESC          quit"
        )

    def action_dismiss(self) -> None:
        self.app.pop_screen()


# ---------------------------------------------------------------------------
# Definitions screen (modal)
# ---------------------------------------------------------------------------

class DefinitionsScreen(Screen):
    """Plain-language definitions of every signal the app computes."""

    BINDINGS = [
        Binding("escape", "dismiss", "Close"),
        Binding("q", "dismiss", "Close"),
    ]

    def compose(self) -> ComposeResult:
        yield Label(
            "[bold]Signal definitions[/bold]  (esc/q to close)\n"
            "\n"
            "[bold]Golden Cross[/bold]\n"
            "  The 50-day moving average crosses [green]above[/green] the 200-day\n"
            "  moving average. Traditionally seen as a bullish signal: recent\n"
            "  momentum has turned positive relative to the long-term trend.\n"
            "\n"
            "[bold]Death Cross[/bold]\n"
            "  The 50-day moving average crosses [red]below[/red] the 200-day\n"
            "  moving average. Traditionally seen as a bearish signal: recent\n"
            "  momentum has turned negative relative to the long-term trend.\n"
            "\n"
            "[bold]Price vs 50d[/bold]\n"
            "  Whether today's closing price is above (bullish) or below\n"
            "  (bearish) the 50-day moving average.\n"
            "\n"
            "[bold]Short-term (7/14/30)[/bold]\n"
            "  Price relative to the 7-, 14- and 30-day moving averages.\n"
            "  [green]Strong bullish[/green]: price above all three.\n"
            "  [red]Strong bearish[/red]: price below all three. Otherwise\n"
            "  bullish/bearish (majority side) or mixed.\n"
            "\n"
            "[bold]Moving average (MA)[/bold]\n"
            "  The average closing price over the last N trading days.\n"
            "  Longer periods (200d) track the long-term trend; shorter\n"
            "  periods (7d) react faster to recent price moves.\n"
            "\n"
            "[bold]Cross stages[/bold] (age of the cross in trading days):\n"
            "  [bold]early[/bold]      — crossed within the last 5 days\n"
            "  [bold]confirmed[/bold]  — 6 to 30 days ago\n"
            "  [bold]matured[/bold]    — more than 30 days ago"
        )

    def action_dismiss(self) -> None:
        self.app.pop_screen()


# ---------------------------------------------------------------------------
# The app
# ---------------------------------------------------------------------------

class CrosswatchApp(App):
    TITLE = "Crosswatch"
    SUB_TITLE = "moving-average trends & cross signals"

    CSS = """
    #dash { height: 1fr; }
    #panels { height: 1fr; overflow-y: auto; }
    .row { height: auto; }
    Panel {
        width: 1fr;
        padding: 1 2;
        border: round $primary;
        background: $surface;
    }
    Panel:focus { border: round $success; }
    #status { height: 1; padding: 0 2; background: $surface; color: $text-muted; }
    """

    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("r", "refresh", "Refresh"),
        Binding("shift+r", "refresh_force", "Force refresh"),
        Binding("t", "cycle_range", "Cycle range"),
        Binding("e", "selection", "Edit selection"),
        Binding("d", "definitions", "Definitions"),
        Binding("f1", "help", "Help"),
        # arrow-key panel navigation (compact keyboards)
        Binding("left", "app.focus_previous", show=False),
        Binding("right", "app.focus_next", show=False),
        Binding("up", "app.focus_previous", show=False),
        Binding("down", "app.focus_next", show=False),
    ]

    def __init__(self, source=None, storage=None):
        super().__init__()
        self.source = source if source is not None else _default_source()
        self.storage = storage or Storage()
        self.config = load_config()
        # restore display names for tickers added via Yahoo-wide search
        register_custom_names(self.config.get("custom_names", {}))
        self.selected: list[str] = list(self.config.get("selected_tickers", []))
        self.status = ""
        self._cache: dict[str, list[Bar]] = {}
        self._ticker_ranges: dict[str, str] = {}
        #: per-ticker last fetch error message (shown on the panel instead of data)
        self._errors: dict[str, str] = {}
        self._load_data()

    # -- data -------------------------------------------------------------
    def _load_data(self) -> None:
        log.info("loading data for %d ticker(s): %s",
                 len(self.selected), ", ".join(self.selected))
        for ticker in self.selected:
            self._errors.pop(ticker, None)
            try:
                if not self.storage.has_bars(ticker):
                    bars = self.source.get_daily_close(ticker)
                    self.storage.store_bars(ticker, bars)
                    self.storage.mark_fetched(ticker)
                    self._cache[ticker] = bars
                    log.info("%s: fetched %d bars", ticker, len(bars))
                else:
                    self._cache[ticker] = self.storage.load_bars(ticker)
                    log.debug("%s: loaded %d bars from cache",
                              ticker, len(self._cache[ticker]))
            except (RuntimeError, sqlite3.Error, OSError, ValueError, TypeError) as exc:
                # never fall back to dummy values: record the error so the
                # panel can show an explicit "data unavailable" state.
                log.error("%s: load failed: %s", ticker, exc)
                self._errors[ticker] = str(exc)
                self._cache[ticker] = []

    def _fetch(self, ticker: str) -> list[Bar]:
        bars = self.source.get_daily_close(ticker)
        if not bars:
            # never mark an empty fetch as "done today" — the panel should
            # report a problem and retry tomorrow, not sit unavailable
            raise RuntimeError(f"no data returned for {ticker}")
        self.storage.store_bars(ticker, bars)
        self.storage.mark_fetched(ticker)
        self._cache[ticker] = bars
        return bars

    def refresh_data(self, force: bool = False) -> str:
        log.info("refresh requested (force=%s) for %d ticker(s)",
                 force, len(self.selected))
        updated = 0
        failed: list[str] = []
        for ticker in self.selected:
            if force or self.storage.needs_fetch(ticker):
                try:
                    bars = self._fetch(ticker)
                    self._errors.pop(ticker, None)
                    updated += 1
                    log.info("%s: refreshed (%d bars)", ticker, len(bars))
                except (RuntimeError, sqlite3.Error, OSError, ValueError, TypeError) as exc:
                    log.error("%s: refresh failed: %s", ticker, exc)
                    self._errors[ticker] = str(exc)
                    # keep any previously cached real data; never inject dummies
                    self._cache[ticker] = self.storage.load_bars(ticker)
                    failed.append(ticker)
            else:
                self._cache[ticker] = self.storage.load_bars(ticker)
        n = len(self.selected)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        if failed:
            return (f"[bold red]✘ FAILED[/bold red] {stamp} — {updated} refreshed, "
                    f"{len(failed)} failed ({', '.join(failed)}). "
                    f"Failed tickers show DATA UNAVAILABLE.")
        if updated == 0:
            return (f"[green]✔ OK[/green] {stamp} — refresh gated (already fetched "
                    f"today). Press Shift+R to force.")
        return (f"[green]✔ OK[/green] {stamp} — refreshed {updated}/{n} "
                f"ticker(s) successfully.")

    def _range_for(self, ticker: str) -> str:
        return self._ticker_ranges.get(ticker, self.config.get("time_range", "1Y"))

    def _sync_selection(self, selected: list[str]) -> None:
        """After the selection screen changes, fetch any newly-added tickers."""
        # compare against the app's *prior* selection: the screen already
        # mutated self.config before calling us, so config can't be the basis.
        # This also dedups Textual firing the handler twice per space-press.
        changed = selected != self.selected
        self.selected = selected
        self.config["selected_tickers"] = selected
        if changed:
            save_config(self.config)
        for ticker in selected:
            try:
                if not self.storage.has_bars(ticker):
                    bars = self._fetch(ticker)
                    self._errors.pop(ticker, None)
                    log.info("%s: newly selected, fetched %d bars", ticker, len(bars))
                elif not self._cache.get(ticker):
                    self._cache[ticker] = self.storage.load_bars(ticker)
            except (RuntimeError, sqlite3.Error, OSError, ValueError, TypeError) as exc:
                log.error("%s: fetch for selection failed: %s", ticker, exc)
                self._errors[ticker] = str(exc)
                self._cache[ticker] = []
        self._render_panels()

    # -- compose ----------------------------------------------------------
    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="dash"):
            self.panels_container = VerticalScroll(id="panels")
            yield self.panels_container
            yield Label("", id="status")
        yield Footer()

    def on_mount(self) -> None:
        if getattr(self.source, "is_mock", False):
            self.status = ("[bold yellow]DEMO MODE[/bold yellow] — CROSSWATCH_MOCK=1; "
                           "prices are offline mock data, NOT real.")
        else:
            errs = len(self._errors)
            if errs:
                self.status = (f"[red]{errs} ticker(s) failed to load[/red] — "
                               f"see panels for details.")
        self._render_panels()

    # -- rendering --------------------------------------------------------
    def _render_panels(self) -> None:
        panels = self.panels_container
        panels.remove_children()
        if not self.selected:
            panels.mount(Static(
                "[bold]No instruments selected. Press [e] to choose.[/bold]", id="empty"))
            self.status = "No instruments selected."
            self.refresh_status()
            return
        # build rows of panels (up to 2 per row); panels are attached to the row
        # BEFORE the row is mounted (a widget needs a mounted parent for children)
        rows: list[tuple[Horizontal, list[Panel]]] = []
        demo = getattr(self.source, "is_mock", False)
        for i in range(0, len(self.selected), 2):
            row = Horizontal(classes="row")
            row_panels: list[Panel] = []
            for ticker in self.selected[i:i+2]:
                panel = Panel(ticker)
                panel.set_data(self._cache.get(ticker, []))
                panel.set_range(self._range_for(ticker))
                panel.set_error(self._errors.get(ticker))
                panel.demo = demo
                panel.display = True
                row_panels.append(panel)
            rows.append((row, row_panels))
        # mount empty rows first, then attach panels to their already-mounted rows
        for row, _ in rows:
            panels.mount(row)
        for row, row_panels in rows:
            for panel in row_panels:
                row.mount(panel)
        # give the first panel focus so arrow keys and 't' work immediately
        # (without this, focus sits on the scroll container and keys no-op)
        if rows and rows[0][1] and self.focused not in [p for _r, ps in rows for p in ps]:
            self.call_after_refresh(rows[0][1][0].focus)
        self.refresh_status()

    def _reload_into_panels(self) -> None:
        for panel in self.query(Panel):
            panel.set_data(self._cache.get(panel.ticker, []))
            panel.set_error(self._errors.get(panel.ticker))
            panel.refresh()

    def refresh_status(self) -> None:
        try:
            self.query_one("#status", Label).update(self.status)
        except Exception:
            pass

    # -- actions ----------------------------------------------------------
    def action_quit(self) -> None:
        self.exit()

    def action_refresh(self) -> None:
        self.status = self.refresh_data(force=False)
        self._reload_into_panels()
        self.refresh_status()

    def action_refresh_force(self) -> None:
        self.status = self.refresh_data(force=True)
        self._reload_into_panels()
        self.refresh_status()

    def action_cycle_range(self) -> None:
        # The focused widget is not guaranteed to be a Panel (at startup the
        # container holds focus, and after modal screens focus can return to
        # the screen body), so fall back to the first panel — otherwise 't'
        # would silently do nothing.
        panel = self.focused if isinstance(self.focused, Panel) else \
            next(iter(self.query(Panel)), None)
        if panel is None:
            self.status = "No panels to change — press [e] to select instruments."
            self.refresh_status()
            return
        if self.focused is not panel:
            panel.focus()
        cur = panel.time_range
        nxt = TIME_RANGES[(TIME_RANGES.index(cur) + 1) % len(TIME_RANGES)] \
            if cur in TIME_RANGES else "1Y"
        panel.set_range(nxt)
        # range is per-ticker only — it must NOT rewrite the global config
        # default (that would silently change future new panels too)
        self._ticker_ranges[panel.ticker] = nxt
        self.status = f"{panel.ticker} range → {nxt}"
        panel.refresh()
        self.refresh_status()

    def action_selection(self) -> None:
        self.push_screen(SelectionScreen(self.selected))

    def action_help(self) -> None:
        self.push_screen(HelpScreen())

    def action_definitions(self) -> None:
        self.push_screen(DefinitionsScreen())


def main() -> None:
    log.info("Crosswatch starting")
    try:
        CrosswatchApp().run()
    except Exception:
        log.exception("fatal error — see log for details")
        raise
    finally:
        log.info("Crosswatch exiting")


if __name__ == "__main__":
    main()
