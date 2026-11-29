"""Label order events and build one row per order life from an `orders` table.

Input is Aditi's DEEP+ `orders` table (docs/data_format.md), loaded with
`schema.load_table`. The labelling rules follow docs/dlimit_identification.md:
DEEP+ never says who changed an order, so D-Limit adjustments are inferred from
their fingerprints (less aggressive move, priority reset, same-side batches, one tick
beyond the NBBO) and user actions are what is left. Two confidence tiers: a batch of
same-side moves is strong evidence; a single order moving one tick behind the NBBO
is weak evidence, because a market maker's own cancel/replace looks the same.

Labels (first match wins):
  add, execute, clear              as on the feed
  dlimit_adjust                    modify; price less aggressive; size unchanged; priority
                                   reset; part of a same-side batch of >= batch_min such
                                   moves within batch_window_ns of each other (high confidence)
  dlimit_adjust_single             same move, not in a batch, but the new price is one tick
                                   beyond the NBB/NBO just before (low confidence)
  dlimit_optin_reprice             modify; price more aggressive; within optin_ms ± tol_ms
                                   after a dlimit_adjust(_single) of the same order life
  dlimit_optin_cancel              delete within optin_ms ± tol_ms after a dlimit_adjust(_single)
  partial_cancel                   modify; size down; price unchanged
  size_increase                    modify; size up; price unchanged (reserve refill or user)
  reprice_other                    any other modify with a price change (user replace,
                                   display-price sliding, or an unbatched D-Limit move)
  cancel                           any other delete
  modify_other                     modify with no price or size change (priority only)
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .schema import PRICE_SCALE

TICK = PRICE_SCALE // 100  # one cent
MS = 1_000_000

LABELS = [
    "add", "execute", "clear", "dlimit_adjust", "dlimit_adjust_single", "dlimit_optin_reprice",
    "dlimit_optin_cancel",
    "partial_cancel", "size_increase", "reprice_other", "cancel", "modify_other",
]


def _nbbo_before(orders: pd.DataFrame, nbbo: pd.DataFrame) -> pd.DataFrame:
    """NBB/NBO in force strictly before each order event (merge_asof on ts_exch_ns)."""
    left = orders[["ts_exch_ns"]].reset_index()
    right = nbbo[["ts_exch_ns", "bid_px", "ask_px"]].sort_values("ts_exch_ns")
    m = pd.merge_asof(left.sort_values("ts_exch_ns"), right, on="ts_exch_ns",
                      direction="backward", allow_exact_matches=False)
    return m.set_index("index").reindex(orders.index)[["bid_px", "ask_px"]]


def add_life_id(orders: pd.DataFrame) -> pd.DataFrame:
    """Order IDs may be reused after a delete (DEEP+ spec), so number each life.

    `life` counts adds per order_id; events before the first add get life 0.
    """
    d = orders.copy()
    is_add = (d["event"] == "add").astype("int64")
    d["life"] = is_add.groupby(d["order_id"], dropna=False).cumsum()
    d.loc[d["event"] == "clear", "life"] = pd.NA
    return d


def label_events(orders: pd.DataFrame, nbbo: pd.DataFrame | None = None, *,
                 batch_min: int = 2, batch_window_ns: int = 0, optin_ms: float = 10.0,
                 tol_ms: float = 1.0, use_batch: bool = True, use_nbbo: bool = True) -> pd.DataFrame:
    """Return `orders` (in seq order) with `life` and `label` columns added.

    nbbo: optional table with ts_exch_ns, bid_px, ask_px (e.g. the IEX + NASDAQ
    NBBO). Without it only the batch test applies (no dlimit_adjust_single).
    batch_window_ns: same-side candidate moves whose timestamps are within this gap of
    the previous one form one batch (0 = identical timestamps). Check on real data
    whether one Signal determination stamps all its modifies with the same ns.
    use_batch / use_nbbo switch the two tests off for sensitivity checks.
    """
    d = add_life_id(orders.sort_values("seq", kind="stable").reset_index(drop=True))
    ev = d["event"]
    is_mod, is_del = ev == "modify", ev == "delete"
    buy = d["side"] == "B"

    p0, p1 = d["price"].astype("Float64"), d["new_price"].astype("Float64")
    s0, s1 = d["size"].astype("Float64"), d["new_size"].astype("Float64")
    price_chg = is_mod & (p0 != p1).fillna(False)
    less_aggr = price_chg & ((buy & (p1 < p0)) | (~buy & (p1 > p0))).fillna(False)
    more_aggr = price_chg & ~less_aggr
    same_size = (s0 == s1).fillna(False)
    priority_reset = (d["flags"].fillna(0).astype("int64") & 1) == 0

    candidate = is_mod & less_aggr & same_size & priority_reset
    batch = pd.Series(False, index=d.index)
    if use_batch and candidate.any():
        c = d.loc[candidate, ["ts_exch_ns", "side"]].copy()
        c["ts"] = c["ts_exch_ns"].astype("int64")
        c = c.sort_values(["side", "ts"], kind="stable")
        gap = c.groupby("side")["ts"].diff()
        cluster = ((gap.isna()) | (gap > batch_window_ns)).cumsum()
        n = cluster.map(cluster.value_counts())
        batch.loc[n.index] = n >= batch_min
    one_beyond = pd.Series(False, index=d.index)
    if use_nbbo and nbbo is not None and len(nbbo):
        q = _nbbo_before(d, nbbo).astype("Float64")
        one_beyond = ((buy & (p1 == q["bid_px"] - TICK)) | (~buy & (p1 == q["ask_px"] + TICK))).fillna(False)
    dlimit_adj = candidate & batch
    dlimit_single = candidate & ~batch & one_beyond

    # time since the latest dlimit_adjust of the same order life (integer ns, no float)
    ts = d["ts_exch_ns"].astype("Int64")
    adj_ts = ts.where(dlimit_adj | dlimit_single)
    keys = [d["order_id"], d["life"]]
    prev = adj_ts.groupby(keys, dropna=False).shift(1)
    last_adj = prev.groupby(keys, dropna=False).ffill()
    since_ms = (ts - last_adj.astype("Int64")).astype("Float64") / MS
    in_window = ((since_ms - optin_ms).abs() <= tol_ms).fillna(False)

    label = np.select(
        [ev == "add", ev == "execute", ev == "clear",
         dlimit_adj,
         dlimit_single,
         is_mod & more_aggr & in_window,
         is_del & in_window,
         is_mod & ~price_chg & (s1 < s0).fillna(False),
         is_mod & ~price_chg & (s1 > s0).fillna(False),
         price_chg,
         is_del],
        ["add", "execute", "clear", "dlimit_adjust", "dlimit_adjust_single", "dlimit_optin_reprice",
         "dlimit_optin_cancel", "partial_cancel", "size_increase", "reprice_other", "cancel"],
        default="modify_other",
    )
    d["label"] = pd.Categorical(label, categories=LABELS)
    return d


def order_lives(labelled: pd.DataFrame, session_end_ns: int | None = None) -> pd.DataFrame:
    """One row per order life: how it started, what happened, how it ended.

    end_reason: executed (fully), cancel, dlimit_optin_cancel, cleared, or open
    (still resting at the end of the data). Lifetimes of open orders run to
    session_end_ns if given, else they are null.
    """
    d = labelled[labelled["event"] != "clear"].copy()
    d["is_exec"] = d["event"] == "execute"
    d["exec_sh"] = d["executed_size"].where(d["is_exec"], 0).fillna(0)
    d["terminal"] = (d["event"] == "delete") | (d["is_exec"] & (d["new_size"] == 0))

    keys = ["order_id", "life"]
    ts = d["ts_exch_ns"].astype("Int64")
    is_add = d["event"] == "add"
    d["add_ts"] = ts.where(is_add)
    d["add_px"] = d["price"].astype("Int64").where(is_add)
    d["add_sz"] = d["size"].astype("Int64").where(is_add)
    d["dl_ts"] = ts.where(d["label"] == "dlimit_adjust")
    for lab, col in (("dlimit_adjust", "n_dl"), ("dlimit_adjust_single", "n_ds"),
                     ("reprice_other", "n_rp"), ("partial_cancel", "n_pc")):
        d[col] = (d["label"] == lab).astype("int64")

    g = d.groupby(keys, sort=False, dropna=False)
    out = pd.DataFrame({
        "side": g["side"].first(),
        "add_ts_ns": g["add_ts"].min(),
        "add_price": g["add_px"].min(),
        "add_size": g["add_sz"].min(),
        "n_events": g.size(),
        "n_executions": g["is_exec"].sum(),
        "executed_shares": g["exec_sh"].sum(),
        "n_dlimit_adjust": g["n_dl"].sum(),
        "n_dlimit_single": g["n_ds"].sum(),
        "n_reprice_other": g["n_rp"].sum(),
        "n_partial_cancel": g["n_pc"].sum(),
        "first_dlimit_ts_ns": g["dl_ts"].min(),
    })

    term = d[d["terminal"]].groupby(keys, dropna=False).last()
    out["end_ts_ns"] = term["ts_exch_ns"].astype("Int64").reindex(out.index)
    reason = term["label"].astype(str).replace({"execute": "executed"}).reindex(out.index)

    # orders still resting when a clear arrives end as "cleared"
    clears = labelled.loc[labelled["event"] == "clear", "ts_exch_ns"].to_numpy()
    if clears.size:
        last_ts = g["ts_exch_ns"].max().astype("int64")
        nxt = np.searchsorted(clears, last_ts.to_numpy(), side="left")
        open_mask = reason.isna().to_numpy() & (nxt < clears.size)
        cleared_ts = pd.Series(np.where(nxt < clears.size, clears[np.minimum(nxt, clears.size - 1)], 0),
                               index=out.index)
        reason[open_mask] = "cleared"
        out.loc[open_mask, "end_ts_ns"] = cleared_ts[open_mask]
    out["end_reason"] = reason.fillna("open")
    if session_end_ns is not None:
        out.loc[out["end_reason"] == "open", "end_ts_ns"] = session_end_ns

    out["lifetime_us"] = (out["end_ts_ns"] - out["add_ts_ns"]).astype("Float64") / 1e3
    out["was_dlimit_adjusted"] = out["n_dlimit_adjust"] > 0
    out["dlimit_touch"] = np.select(
        [out["n_dlimit_adjust"] > 0, out["n_dlimit_single"] > 0],
        ["dlimit_batch", "dlimit_single_only"], default="not_adjusted")
    int_cols = ["n_events", "n_executions", "executed_shares", "n_dlimit_adjust", "n_dlimit_single",
                "n_reprice_other", "n_partial_cancel"]
    out[int_cols] = out[int_cols].astype("int64")
    for c in ("add_ts_ns", "add_price", "add_size", "first_dlimit_ts_ns", "end_ts_ns"):
        out[c] = out[c].astype("Int64")
    return out.reset_index()


def label_counts(labelled: pd.DataFrame) -> pd.Series:
    return labelled["label"].value_counts().reindex(LABELS, fill_value=0)


def fate_summary(lives: pd.DataFrame) -> pd.DataFrame:
    """Count of order lives by end reason, split by D-Limit evidence (batch = high
    confidence, single_only = low confidence, not_adjusted)."""
    t = pd.crosstab(lives["end_reason"], lives["dlimit_touch"], margins=True)
    order = [c for c in ("dlimit_batch", "dlimit_single_only", "not_adjusted", "All") if c in t.columns]
    return t[order]
