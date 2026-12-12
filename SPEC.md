# Crosswatch — TUI Specification

**Project:** `crosswatch`
**Language:** Python 3.14
**UI framework:** Textual (v8.x)
**Status:** v1 — implemented, tested, shared
**Author:** Daniel (with Pi)
**Date:** 2026-12-11

### Decisions log
| # | Decision | Status |
|---|----------|--------|
| 1 | Free API (yfinance), no real-time | **confirmed** |
| 2 | Fetch **once per trading day**, cached | **confirmed** |
| 3 | Persistence: SQLite + JSON under `~/.local/share/crosswatch/` | **confirmed** |
| 4 | Pattern set: **Golden Cross, Death Cross, Price-vs-50d, short-term 7/14/30 alignment** (4 patterns) | **confirmed** |
| 5 | Universe: indices only v1 (6 indices); commodities/stocks later | **confirmed** |
| 6 | Action prompting a+b+c: flag signals + suggest actions + stage early/confirmed/matured; disclaimed non-advice | **confirmed** |
| 7 | No on-panel disclaimer line (removed 2026-12-12); signal meanings available on demand via the **Definitions** screen (`d`) | **confirmed** |
| 8 | Selection editor opened with `e` (*edit*, not `n`/*new*); Enter confirms, Space toggles | **confirmed** |
| 9 | Keyboard navigation uses **arrow keys only** (compact keyboard: no Home/PageUp/PageDown) | **confirmed** |
| 10 | App renamed **Crosswatch** (2026-12-12): package, repo and env vars (`CROSSWATCH_HOME`, `CROSSWATCH_MOCK`); curses UI removed — Textual is the only UI | **confirmed** |
| 11 | Extended universe (indices/stocks/commodities/crypto) with **live search** + **Yahoo-wide search** (Enter in the selection screen, `yfinance.Search`) | **confirmed** |
| 12 | Diagnostics go to a rotating log file under the data dir (`crosswatch.log`); `CROSSWATCH_LOG=debug` for console output | **confirmed** |

---

## 1. Purpose

A terminal application that lets a user subscribe to a set of major stock-market
indices, computes short- and long-term moving averages, and surfaces rule-based
technical signals (e.g. Golden Cross / Death Cross) to prompt informed investor
action. The display is designed to be *action-oriented*, not just informational.

This is an analysis/decision-support tool, **not financial advice**.
Per decision 7 (2026-12-12), no disclaimer line is rendered in the UI; the
app instead offers an on-demand **Definitions** screen (`d`) explaining each
signal in plain language.

---

## 2. Scope

### v1 (in scope)
- Ticker universe limited to major indices: `^GSPC`, `^IXIC`, `^FTSE`, `^N225`,
  `^GDAXI`, `^DJI`.
- Moving averages over **7, 14, 30, 50, 200** trading days.
- Multi-select of indices; selected set persists across sessions.
- Interactivity: view, navigate & select assets; **change the displayed time range**;
  **refresh** data; **filter** the ticker list.
- Rule engine for Golden Cross / Death Cross and basic trend alignment.
- Action prompting based on rule output, with on-demand signal definitions (`d`).
- Session persistence: config + latest MA results + price history cache.
- Manual refresh; MA recompute on demand.
- Works offline after the first fetch of each series (cached).

### Out of scope (v1)
- Real-time streaming data.
- Commodities / individual stocks (architecture leaves room for them, see §8).
- Broker integration / order placement.
- Web UI.

---

## 3. Confirmed Decisions

All six items below are confirmed and frozen for v1.

| # | Topic | Confirmed decision |
|---|-------|--------------------|
| 1 | Data source | **yfinance** (Yahoo, free, no API key) behind a pluggable `PriceSource` interface; ships with a deterministic `MockSource` for offline dev/test |
| 2 | Update frequency | **Once per trading day** — fetch daily close, cache in SQLite, reuse cached data; no intraday refresh |
| 3 | Persistence | **SQLite** for price history + saved MA results + signals; small **JSON** for user config; both under `~/.local/share/crosswatch/` |
| 4 | Pattern set (≤5) | **Golden Cross, Death Cross, Price-vs-50d, short-term 7/14/30 alignment** (4 patterns). Cross = MA50 vs MA200 |
| 5 | Ticker universe | 6 major indices v1; architecture generic to allow commodities/stocks later |
| 6 | Action prompting | a+b+c: flag signals + suggest actions + stage early/confirmed/matured; no on-panel disclaimer — meanings on demand via Definitions screen (`d`) |

---

## 4. User Stories

- As a user, I can launch the app and see my previously selected indices and their
  latest stored MA results immediately (offline).
- As a user, I can select/deselect indices from the universe and the selection is
  remembered next session.
- As a user, I can see, for each selected index: current price, daily change,
  update time, and all five moving averages with trend direction.
- As a user, I can see whether price is above/below each MA at a glance (colour).
- As a user, I can see detected Golden/Death Cross signals with the confirmation
  date and stage (early/confirmed/matured).
- As a user, I can refresh data manually, and I'm told when data was last fetched
  vs. when it's stale.
- As a user, I can quit cleanly; everything worth keeping is persisted.

---

## 5. Architecture

```
┌──────────────────────────────────────────────────────────────┐
│                      Textual UI layer (app.py)                │
│  CrosswatchApp ──► Panel grid  + SelectionScreen / HelpScreen │
│                   / DefinitionsScreen (modals)                │
└───────────────▲──────────────────────────────────────────────┘
                │  commands (refresh, select, quit)
┌───────────────┴──────────────────────────────────────────────┐
│                        Application / Controller               │
│  holds selected tickers, orchestrates fetch → compute → draw   │
└───────────────▲──────────────────────────────────────────────┘
                │  price data
┌───────────────┴──────────────────────────────────────────────┐
│                       Domain / Service layer                  │
│   IndicatorService (MA calc)   │   SignalService (rules)      │
│   PriceSource (interface)      │   Repository (persistence)   │
└──────────────────────────────────────────────────────────────┘
                │
┌───────────────┴──────────────────────────────────────────────┐
│   Adapters:   yfinance.YfinanceSource     sqlite.SqliteRepo    │
```

### Layers
1. **UI layer** (Textual, `app.py`) — dashboard of panels plus modal screens
   (selection with live + Yahoo-wide search, help, definitions). Rendering only;
   no business logic.
2. **Controller** — wires user commands to the service layer and re-renders.
3. **Service layer** — pure Python, no I/O, no UI:
   - `IndicatorService`: computes MAs, daily change, trend direction.
   - `SignalService`: runs rules (§7) over indicator output.
4. **Repositories / adapters** — persistence (SQLite + JSON) and data source
   (yfinance). Swappable behind interfaces for testability.

---

## 6. Moving Averages

- Periods: **7, 14, 30, 50, 200** trading days.
- Formula: simple moving average over the most recent `n` daily **closing** prices,
  inclusive of today if today's close is final, else excluding today.
- Minimum required history: `200 + buffer` (~210) trading days. Tickers lacking
  enough history are shown as "insufficient data".
- Each MA presented with:
  - current value,
  - trend direction vs. previous value (▲ rising / ▼ falling / – flat),
  - relative position of price vs. MA (above = bullish short-term, below = bearish).
- Data is daily bars; no intraday. "Today's" value uses the last available close.

---

## 7. Rule / Signal Engine

### 7.1 Golden Cross / Death Cross
- Signal is the relationship between **MA50** and **MA200**.
  - **Golden Cross**: MA50 crosses **above** MA200 (bullish).
  - **Death Cross**: MA50 crosses **below** MA200 (bearish).
- A cross is detected when the relative order of MA50/MA200 flipped versus the
  previous trading day.
- The engine records the **confirmation date** (the first day the flip is true).

### 7.2 Signal staging
- **early** — cross confirmed within the last ~5 trading days.
- **confirmed** — cross intact, held 6–30 days.
- **matured** — cross held >30 days (may be late-stage; watch for exhaustion).

### 7.3 Short-term alignment (supporting signal)
- 7/14/30 MAs used to describe short-term trend: e.g. "price above 7/14/30 → bullish
  short-term"; used to refine the action prompt, not as standalone cross signals.

### 7.4 Action prompt generation (rule-based, non-advice)
Rules map (signal stage + alignment) → suggested action, e.g.:

| Signal state | Action prompt |
|--------------|---------------|
| New Golden Cross (early) | "Trend turning bullish — monitor for confirmation." |
| Golden Cross (confirmed) | "Bullish trend established — consider accumulation." |
| Golden Cross (matured) | "Bullish trend maturing — consider partial profit-taking." |
| New Death Cross (early) | "Trend turning bearish — monitor for confirmation." |
| Death Cross (confirmed) | "Bearish trend — consider reducing exposure." |
| Death Cross (matured) | "Down-trend maturing — watch for reversal signs." |
| No cross | "No 50/200 cross. Short-term: bullish/bearish/flat." |

Per decision 7 the fixed on-panel disclaimer line has been **removed**. Signal
meanings are documented on the on-demand **Definitions** screen (`d`), which
defines Golden Cross, Death Cross, Price-vs-50d, short-term 7/14/30 alignment,
moving averages and the early/confirmed/matured stages.

---

## 8. Data Source & Caching

- `PriceSource` interface: `get_daily_close(ticker, min_days=210) -> list[Bar]` where
  `Bar = (date, close)`.
- v1 adapter: `YfinanceSource` (yfinance).
- **Fetch policy**: on first selection of a ticker, fetch ~1y of daily history and
  store in SQLite. Subsequent runs read from cache; refresh via `[r]` re-checks the
  source but is rate-gated (see below).
- **Rate gating**: no more than **one external fetch per ticker per day** (item 2
  default) to respect free-API limits. Dashboard shows "last updated" so staleness
  is visible.
- **Offline**: app starts and renders stored data with no network access.

---

## 9. Persistence

Location: `~/.local/share/crosswatch/`

### 9.1 SQLite (`trends.db`)
- `bars(ticker, date, close)` — cached price history (PK: ticker+date).
- `ma_results(ticker, date, ma7, ma14, ma30, ma50, ma200, trend…)` — latest computed
  MA results per ticker, persisted so the dashboard can render without recomputing.
- `signals(ticker, type, crossed_at, stage, …)` — last-known cross state.

### 9.2 JSON (`config.json`)
- `selected_tickers: list[str]` — the user's chosen set (persists across sessions).
- `settings` — future knobs (e.g. MA periods, refresh interval).

---

## 10. UI Layout & Interaction

### 10.1 Screens
1. **Selection screen** — checkbox list of the universe; `[space]` toggles,
   `[enter]` confirms, `[q]` quits. Persists.
2. **Dashboard** — one panel per selected index, laid out in a grid that adapts to
   terminal size; panels scroll if there are many.
3. **Filter** — a text filter on the selection screen (and optionally the dashboard)
   narrows the ticker list by substring (e.g. type `FTSE` to filter to FTSE 100).

### 10.2 Dashboard panel (per index)

Each panel shows its currently selected time range (e.g. `[range: 1Y]`) and can
be filtered. A compact history sparkline (price over the active range) is drawn
above the MA table when space allows.

```
┌─ ^GSPC  S&P 500 ────────────────────────────────────────────┐
│  $6,142.31   ▲ +0.6%    (data: 2026-12-10)                  │
│  ───────────────────────────────────────────────────────────│
│  MA    value      trend   price vs MA                       │
│   7d   6,098.10   ▲       above   (bullish short)           │
│  14d   6,070.42   ▲       above                             │
│  30d   6,005.88   ▼       above                             │
│  50d   5,941.20   ▲       above                             │
│ 200d   5,510.77   ▲       above   (MA50 > MA200)            │
│  ───────────────────────────────────────────────────────────│
│  SIGNAL:  ▲ Golden Cross confirmed 2026-11-28 (early)       │
│  ACTION:  Trend turning bullish — monitor for confirmation. │
└─────────────────────────────────────────────────────────────┘
```

### 10.3 Keybindings
| Key | Action |
|-----|--------|
| `Tab` / `←` `→` | move focus between index panels |
| `space` | toggle (add/remove) current index selection |
| `r` | force refresh (rate-gated) |
| `e` | edit tracked indices (selection screen; Enter/ESC confirm, Space toggles) |
| `/` | open filter box (type to filter ticker list) |
| `t` | change time range (e.g. 3M / 6M / 1Y / 5Y) for the focused panel |
| `d` | definitions screen (plain-language signal meanings) |
| `q` / `ESC` | quit (confirm on selection screen) |
| `?` | help overlay |

> Keyboard note: navigation relies on **arrow keys and Tab only** — no
> Home/End/PageUp/PageDown (decision 9, compact keyboard).
| resize | handled; dashboard reflows to terminal size |

> **Time range** is configurable **per panel** and drives both the MA window context
> shown and any history/trend display. **Filter** applies to the ticker picker list
> (and optionally a filtered view on the dashboard).

### 10.4 Colour semantics (terminal-safe)
- **green** = bullish (price above MA / rising),
- **red** = bearish (price below MA / falling),
- **yellow** = crossing / caution,
- **dim** = stale data or insufficient history.

---

## 11. Non-Functional Requirements

- **Robustness**: safe shutdown; corrupt config tolerated (defaults + logged);
  atomic config writes; diagnostics in a rotating log file (`crosswatch.log`).
- **Network resilience**: fetch failures degrade gracefully — show cached data,
  or an explicit "DATA UNAVAILABLE" panel (never dummy values); never crash the TUI.
- **Testability**: domain layer pure & I/O-free; adapters mocked in tests;
  headless UI tests via Textual's `run_test()`.
- **Performance**: rendering is O(panels × periods); trivial on modern terminals.
- **Dependencies**: `textual`, `yfinance` (+ stdlib `sqlite3`, `unittest`).

---

## 12. Implementation Plan (suggested order)

1. **Domain model + persistence** — schema, repository, config load/save.
2. **IndicatorService** — MA calc + unit tests (golden vectors).
3. **SignalService** — cross detection + staging + action prompts + tests.
4. **PriceSource adapters** — yfinance + in-memory/mock for tests.
5. **SelectionScreen** — searchable picker with persistence.
6. **Dashboard** — panels, colours, keybindings, resize.
7. **Controller wiring** — fetch → compute → persist → render; refresh/rate-gate.
8. **End-to-end smoke test** with a stubbed source.

---

## 13. Implemented Status (2026-12-11)

Implemented:
- Domain types (`Bar`, `Instrument` with category), `PriceSource` interface,
  `MockSource` (offline/dev, explicit opt-in via `CROSSWATCH_MOCK=1`).
- `IndicatorService` logic (MAs + MA set) and rule engine (cross detection,
  staging, action prompts) — pure & tested.
- Persistence layer (`Storage`: SQLite bars/ma_results/signals + JSON config,
  atomic writes, corrupt-config tolerance).
- Textual UI: dashboard panels, searchable selection screen (live filter +
  Yahoo-wide search via `yfinance.Search`), help & definitions overlays.
- `YfinanceSource` wired as the default data source; once-per-day fetch gate;
  explicit DATA UNAVAILABLE state on failure (no dummy-data fallback).
- Logging to a rotating file under the data dir.

Future ideas (not committed):
- [ ] Per-panel news/earnings context.
- [ ] Alerting (e.g. Telegram) when a cross fires.
- [ ] Backtest harness for the rule engine.
- [ ] Dashboard grid/scroll layout for many panels; per-panel time range.
- [ ] Sparkline (price over active range) in panels.

### Open items
- [ ] Ticker universe configurable in `config.json` (optional later).
- [ ] Commodities/stocks in a later version (design allows it).
