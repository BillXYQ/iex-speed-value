"""Read the course IEX DEEP parser's Strategy Studio tick file and build a `bbo` table.

The course parser (`iexdownloaderparser`, by Prof. Lariviere) writes one tick file
per symbol and day, e.g. `tick_SPY_20220801.txt.gz`, with two row types:

  P (price level update):
    collection_time, source_time, seq, P, IEX, side(1=bid, 2=ask), price, size, , , , is_partial
  T (trade):
    collection_time, source_time, seq, T, IEX, price, size

Timestamps are UTC strings with nanoseconds. Notes from reading the parser:
  * collection_time = pcap capture time  -> `ts_capture_ns`.
  * source_time     = IEX-TP packet *send time*, not the message's own event
    timestamp (the parser does not write that one to the tick file). In Aditi's
    format that is `ts_send_ns`; the bbo table has no such column, so we use it as
    a stand-in for `ts_exch_ns` and flag the difference in docs/data_format.md.
  * is_partial = 1 means more updates for the same IEX event follow; 0 means the
    event is complete. A BBO is only emitted after complete events.
  * size = 0 removes a price level. (The course StockBook inserts a zero-size level
    when a removal arrives for an unknown price; we ignore such removals instead.)

This is an adapter for the DEEP sample we already have; the research code itself
only depends on the `bbo` format, so Aditi's DEEP+ parser output (read with
`schema.load_table`) can replace it without downstream changes.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .schema import BBO_COLUMNS, PRICE_SCALE

TICK_COLUMNS = ["collection_time", "source_time", "seq", "kind", "venue_raw",
                "f5", "f6", "f7", "f8", "f9", "f10", "f11"]


def _to_ns(s: pd.Series) -> np.ndarray:
    return pd.to_datetime(s, utc=True).astype("int64").to_numpy()


def read_tick_file(path: str | Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (levels, trades) from a course tick file.

    levels: ts_exch_ns, ts_capture_ns, seq, side ('B'/'S'), price (int), size, is_partial (bool)
    trades: ts_exch_ns, ts_capture_ns, seq, price (int), size
    """
    raw = pd.read_csv(path, header=None, names=TICK_COLUMNS, dtype=str)

    p = raw[raw["kind"] == "P"]
    levels = pd.DataFrame({
        "ts_exch_ns": _to_ns(p["source_time"]),
        "ts_capture_ns": _to_ns(p["collection_time"]),
        "seq": p["seq"].astype("int64").to_numpy(),
        "side": np.where(p["f5"].to_numpy() == "1", "B", "S"),
        "price": np.rint(p["f6"].astype(float).to_numpy() * PRICE_SCALE).astype("int64"),
        "size": p["f7"].astype("int64").to_numpy(),
        "is_partial": p["f11"].to_numpy() == "1",
    })

    t = raw[raw["kind"] == "T"]
    trades = pd.DataFrame({
        "ts_exch_ns": _to_ns(t["source_time"]),
        "ts_capture_ns": _to_ns(t["collection_time"]),
        "seq": t["seq"].astype("int64").to_numpy(),
        "price": np.rint(t["f5"].astype(float).to_numpy() * PRICE_SCALE).astype("int64"),
        "size": t["f6"].astype("int64").to_numpy(),
    })
    return levels.reset_index(drop=True), trades.reset_index(drop=True)


def build_bbo(levels: pd.DataFrame, venue: str = "IEX", symbol: str = "SPY") -> pd.DataFrame:
    """Replay price-level updates and emit one row whenever the BBO changes.

    A row is emitted only after a complete event (is_partial == False) and only
    if best bid/ask price or size differs from the previous emitted row. An empty
    side has a null price and size 0.
    """
    bids: dict[int, int] = {}
    asks: dict[int, int] = {}
    best_bid: int | None = None
    best_ask: int | None = None
    last = (None, None, None, None)
    out = []

    cols = [levels[c].to_numpy() for c in ("ts_exch_ns", "ts_capture_ns", "seq", "side", "price", "size", "is_partial")]
    for ts_e, ts_r, seq, side, px, size, partial in zip(*cols):
        book = bids if side == "B" else asks
        if size == 0:
            if px in book:
                del book[px]
                if side == "B" and px == best_bid:
                    best_bid = max(bids) if bids else None
                elif side == "S" and px == best_ask:
                    best_ask = min(asks) if asks else None
        else:
            book[px] = size
            if side == "B" and (best_bid is None or px > best_bid):
                best_bid = px
            elif side == "S" and (best_ask is None or px < best_ask):
                best_ask = px

        if partial:
            continue
        cur = (best_bid, bids.get(best_bid, 0) if best_bid is not None else 0,
               best_ask, asks.get(best_ask, 0) if best_ask is not None else 0)
        if cur != last:
            out.append((ts_e, ts_r, seq, *cur))
            last = cur

    df = pd.DataFrame(out, columns=["ts_exch_ns", "ts_capture_ns", "seq", "bid_px", "bid_sz", "ask_px", "ask_sz"])
    df.insert(3, "venue", venue)
    df.insert(4, "symbol", symbol)
    return df.astype({c: t for c, (t, _) in BBO_COLUMNS.items()})[list(BBO_COLUMNS)]


def levels_table(levels: pd.DataFrame, venue: str = "IEX", symbol: str = "SPY") -> pd.DataFrame:
    """Course tick-file levels -> the proposed DEEP `levels` table (schema.LEVEL_COLUMNS).

    Stand-in until Aditi's DEEP decoder exists: ts_exch_ns here is the IEX-TP send
    time (see read_tick_file), ts_send_ns is the same value, and flags = 0 for a
    partial (mid-event) update, 1 for event complete.
    """
    from .schema import LEVEL_COLUMNS
    out = pd.DataFrame({
        "ts_exch_ns": levels["ts_exch_ns"].astype("int64"),
        "ts_capture_ns": levels["ts_capture_ns"].astype("Int64"),
        "ts_send_ns": levels["ts_exch_ns"].astype("Int64"),
        "venue": venue, "symbol": symbol,
        "side": levels["side"], "price": levels["price"].astype("int64"),
        "size": levels["size"].astype("int64"),
        "flags": np.where(levels["is_partial"], 0, 1).astype("int64"),
        "seq": levels["seq"].astype("int64"),
        "message_type": np.where(levels["side"] == "B", "8", "5"),
    })
    return out.astype({c: t for c, (t, _) in LEVEL_COLUMNS.items()})[list(LEVEL_COLUMNS)]


def trades_table(trades: pd.DataFrame, venue: str = "IEX", symbol: str = "SPY") -> pd.DataFrame:
    """Course tick-file trades -> the proposed DEEP `trades` table (no trade id / flags)."""
    from .schema import TRADE_COLUMNS
    out = pd.DataFrame({
        "ts_exch_ns": trades["ts_exch_ns"].astype("int64"),
        "ts_capture_ns": trades["ts_capture_ns"].astype("Int64"),
        "ts_send_ns": trades["ts_exch_ns"].astype("Int64"),
        "venue": venue, "symbol": symbol,
        "price": trades["price"].astype("int64"), "size": trades["size"].astype("int64"),
        "trade_id": pd.array([pd.NA] * len(trades), dtype="Int64"),
        "sale_flags": pd.array([pd.NA] * len(trades), dtype="Int64"),
        "seq": trades["seq"].astype("int64"), "message_type": "T",
    })
    return out.astype({c: t for c, (t, _) in TRADE_COLUMNS.items()})[list(TRADE_COLUMNS)]
