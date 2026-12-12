"""Persistence (spec §9). SQLite for bars + MA results + signals;
a small JSON file for user config. Data lives under ~/.local/share/crosswatch/."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from datetime import date

from .data import Bar
from .logs import log

APP_DIR = Path(os.environ.get("CROSSWATCH_HOME", Path.home() / ".local" / "share" / "crosswatch"))
CONFIG_PATH = APP_DIR / "config.json"
DB_PATH = APP_DIR / "trends.db"

DEFAULT_CONFIG = {
    "selected_tickers": [],  # persisted across sessions (spec §9.2)
    "time_range": "1Y",
    "settings": {},
}


def ensure_dir() -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# JSON config
# ---------------------------------------------------------------------------


def load_config() -> dict:
    """Load user config, tolerating a corrupt/missing file (logs + defaults)."""
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_PATH) as f:
            loaded = json.load(f)
        if not isinstance(loaded, dict):
            raise ValueError(f"config is {type(loaded).__name__}, expected object")
        cfg.update(loaded)
    except FileNotFoundError:
        pass
    except (json.JSONDecodeError, OSError, ValueError) as exc:
        log.warning("config unreadable (%s); using defaults: %s", CONFIG_PATH, exc)
    selected = cfg.get("selected_tickers")
    if not isinstance(selected, list):
        cfg["selected_tickers"] = []
    cfg.setdefault("time_range", "1Y")
    custom = cfg.get("custom_names")
    if not isinstance(custom, dict):
        cfg["custom_names"] = {}
    return cfg


def save_config(cfg: dict) -> None:
    """Atomically persist config (write temp file then rename)."""
    ensure_dir()
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    try:
        with open(tmp, "w") as f:
            json.dump(cfg, f, indent=2)
        tmp.replace(CONFIG_PATH)
    except OSError as exc:
        log.error("failed to save config to %s: %s", CONFIG_PATH, exc)
        raise


# ---------------------------------------------------------------------------
# SQLite
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS bars(
    ticker TEXT NOT NULL,
    date   TEXT NOT NULL,
    close  REAL NOT NULL,
    PRIMARY KEY (ticker, date)
);
CREATE TABLE IF NOT EXISTS ma_results(
    ticker TEXT NOT NULL,
    date   TEXT NOT NULL,
    price  REAL NOT NULL,
    ma7    REAL, ma14 REAL, ma30 REAL, ma50 REAL, ma200 REAL,
    PRIMARY KEY (ticker, date)
);
CREATE TABLE IF NOT EXISTS signals(
    ticker      TEXT NOT NULL,
    cross_type  TEXT NOT NULL,
    crossed_at  TEXT,
    stage       TEXT,
    PRIMARY KEY (ticker)
);
CREATE TABLE IF NOT EXISTS meta(
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


class Storage:
    def __init__(self, path: Path = DB_PATH) -> None:
        # create the parent of THIS path (not just the global APP_DIR) so a
        # custom location works even if its directory does not yet exist
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        self.path = path
        self.conn = sqlite3.connect(path)
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    # -- bars -------------------------------------------------------------
    def store_bars(self, ticker: str, bars: list[Bar]) -> None:
        self.conn.executemany(
            "INSERT OR REPLACE INTO bars(ticker,date,close) VALUES (?,?,?)",
            [(ticker, b.date.isoformat(), b.close) for b in bars],
        )
        self.conn.commit()

    def load_bars(self, ticker: str, last_n: int | None = None) -> list[Bar]:
        sql = "SELECT date, close FROM bars WHERE ticker=? ORDER BY date"
        rows = self.conn.execute(sql, (ticker,)).fetchall()
        bars: list[Bar] = []
        bad = 0
        for r in rows:
            try:
                bars.append(Bar(date=date.fromisoformat(r[0]), close=float(r[1])))
            except (ValueError, TypeError):
                bad += 1
        if bad:
            log.warning("%s: skipped %d corrupt bar row(s)", ticker, bad)
        if last_n is not None:
            bars = bars[-last_n:]
        return bars

    def has_bars(self, ticker: str) -> bool:
        row = self.conn.execute("SELECT 1 FROM bars WHERE ticker=? LIMIT 1", (ticker,)).fetchone()
        return row is not None

    # -- fetch gate (spec §8: once per day) -------------------------------
    def last_fetched(self, ticker: str) -> date | None:
        row = self.conn.execute(
            "SELECT value FROM meta WHERE key=?", (f"last_fetched:{ticker}",)
        ).fetchone()
        if row is None:
            return None
        try:
            return date.fromisoformat(row[0])
        except (ValueError, TypeError):
            log.warning("corrupt last-fetched meta for %s: %r", ticker, row[0])
            return None

    def mark_fetched(self, ticker: str, day: date | None = None) -> None:
        day = day or date.today()
        self.conn.execute(
            "INSERT OR REPLACE INTO meta(key,value) VALUES (?,?)",
            (f"last_fetched:{ticker}", day.isoformat()),
        )
        self.conn.commit()

    def needs_fetch(self, ticker: str) -> bool:
        """True if this ticker has never been fetched today (once-per-day gate)."""
        last = self.last_fetched(ticker)
        return last is None or last < date.today()

    # -- MA results -------------------------------------------------------
    def store_ma(self, ticker: str, as_of: date, price: float, points) -> None:
        def p(period: int):
            for po in points:
                if po.period == period:
                    return po.value
            return None

        self.conn.execute(
            "INSERT OR REPLACE INTO ma_results(ticker,date,price,ma7,ma14,ma30,ma50,ma200) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (ticker, as_of.isoformat(), price, p(7), p(14), p(30), p(50), p(200)),
        )
        self.conn.commit()

    def load_latest_ma(self, ticker: str):
        row = self.conn.execute(
            "SELECT date, price, ma7, ma14, ma30, ma50, ma200 "
            "FROM ma_results WHERE ticker=? ORDER BY date DESC LIMIT 1",
            (ticker,),
        ).fetchone()
        if row is None:
            return None
        return {
            "date": row[0], "price": row[1],
            "ma7": row[2], "ma14": row[3], "ma30": row[4],
            "ma50": row[5], "ma200": row[6],
        }

    # -- signals ----------------------------------------------------------
    def store_signal(self, ticker: str, cross: str, crossed_at: str | None, stage: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO signals(ticker,cross_type,crossed_at,stage) VALUES (?,?,?,?)",
            (ticker, cross, crossed_at, stage),
        )
        self.conn.commit()

    def load_signal(self, ticker: str):
        row = self.conn.execute(
            "SELECT cross_type, crossed_at, stage FROM signals WHERE ticker=?",
            (ticker,),
        ).fetchone()
        if row is None:
            return None
        return {"cross": row[0], "crossed_at": row[1], "stage": row[2]}
