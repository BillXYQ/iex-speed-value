"""Combine per-venue `bbo` tables into one best bid/offer across venues.

With our data this is IEX + NASDAQ only, not the full SIP NBBO; label it that way
in results. Rows are emitted at every input row; the best bid is the highest bid
and the best offer the lowest offer across venues' latest quotes (empty sides,
i.e. null prices, are ignored). Ties in ts_exch_ns are applied in input order and
only the last state at each timestamp is kept.
"""

from __future__ import annotations

import pandas as pd


def build_nbbo(bbos: list[pd.DataFrame]) -> pd.DataFrame:
    """Return ts_exch_ns, bid_px, ask_px, n_bid_venues, n_ask_venues (prices Int64)."""
    parts = []
    for i, b in enumerate(bbos):
        if not len(b):
            continue
        venue = str(b["venue"].iloc[0])
        parts.append(pd.DataFrame({
            "ts_exch_ns": b["ts_exch_ns"].astype("int64").to_numpy(),
            "order": i, "pos": range(len(b)), "venue": venue,
            "bid_px": b["bid_px"].astype("Int64").to_numpy(),
            "ask_px": b["ask_px"].astype("Int64").to_numpy(),
        }))
    if not parts:
        return pd.DataFrame(columns=["ts_exch_ns", "bid_px", "ask_px", "n_bid_venues", "n_ask_venues"])
    allq = pd.concat(parts).sort_values(["ts_exch_ns", "order", "pos"], kind="stable").reset_index(drop=True)

    wide_bid = allq.pivot(columns="venue", values="bid_px")
    wide_ask = allq.pivot(columns="venue", values="ask_px")
    # carry each venue's latest quote forward; a null price after a quote means an empty side,
    # so forward-fill on a "has quoted" basis rather than on the price itself
    quoted = allq.pivot(columns="venue", values="pos").notna()
    for w in (wide_bid, wide_ask):
        for v in w.columns:
            seen = quoted[v].cumsum()
            w[v] = w[v].where(quoted[v]).groupby(seen).transform("first").where(seen > 0)

    out = pd.DataFrame({
        "ts_exch_ns": allq["ts_exch_ns"],
        "bid_px": wide_bid.max(axis=1, skipna=True).astype("Int64"),
        "ask_px": wide_ask.min(axis=1, skipna=True).astype("Int64"),
        "n_bid_venues": wide_bid.notna().sum(axis=1),
        "n_ask_venues": wide_ask.notna().sum(axis=1),
    })
    return out.drop_duplicates("ts_exch_ns", keep="last").reset_index(drop=True)
