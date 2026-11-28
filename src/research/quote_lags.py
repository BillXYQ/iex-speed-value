"""Q1/Q2: how fast IEX's exposed quote follows a NASDAQ move, and who moved it.

Works on two `bbo` tables (Aditi's format), so it runs on DEEP+, DEEP, TOPS or
TAQ-derived quotes alike. With a labelled DEEP+ `orders` table (order_fates.
label_events) each response is also attributed to the order event that caused it,
joined on `seq` (the IEX bbo row carries the seq of the message that changed it).

Event (per side): NASDAQ best bid falls by >= min_move ticks to b_new, and IEX's
best bid just before t0 is above b_new, i.e. IEX is left alone at a stale, too-high
bid p. Mirror image on the ask side (NASDAQ ask rises, IEX ask below it).
`crossed` marks the subset where the stale IEX quote is takeable for a profit
before fees (IEX bid >= NASDAQ ask, or IEX ask <= NASDAQ bid).

Response: the first IEX bbo row at or after t0 where IEX's best price on that side
has left p in the direction of the move (bid < p, ask > p) or the side is empty.
Outcomes: responded; nasdaq_reverted (NASDAQ came back to p or beyond first);
censored (no response within window_us); data_end (data ended inside the window).

Builds on Aditi's research/quote_lags.py (same event idea); differences: the
response must leave the exposed price, NASDAQ reverts are separated, same-ns ties
are kept and flagged rather than dropped, and responses can be attributed to order
events. Cross-venue lags depend on how well the two exchanges' clocks agree.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .schema import PRICE_SCALE

TICK = PRICE_SCALE // 100
US = 1_000
SPEED_BUMP_US = 350

# order-event labels grouped for reporting (order_fates.LABELS)
LABEL_GROUP = {
    "dlimit_adjust": "IEX D-Limit reprice", "dlimit_optin_reprice": "IEX D-Limit reprice",
    "dlimit_optin_cancel": "IEX D-Limit opt-in cancel",
    "cancel": "cancel", "partial_cancel": "cancel",
    "reprice_other": "other reprice", "modify_other": "other reprice", "size_increase": "other reprice",
    "execute": "executed (sniped)", "clear": "book cleared", "add": "other",
}


def _arrays(bbo: pd.DataFrame):
    b = bbo.sort_values(["ts_exch_ns", "seq"], kind="stable").drop_duplicates("ts_exch_ns", keep="last")
    f = lambda c: b[c].astype("Float64").to_numpy(dtype="float64", na_value=np.nan)  # noqa: E731
    return b["ts_exch_ns"].to_numpy("int64"), f("bid_px"), f("ask_px"), b["seq"].to_numpy("int64")


def find_events(nasdaq_bbo: pd.DataFrame, iex_bbo: pd.DataFrame, *, min_move_ticks: int = 1,
                window_us: float = 5_000, start_ns: int | None = None,
                end_ns: int | None = None) -> pd.DataFrame:
    """One row per (NASDAQ move, side) that leaves an IEX quote exposed."""
    nts, nbid, nask, _ = _arrays(nasdaq_bbo)
    its, ibid, iask, iseq = _arrays(iex_bbo)
    win = int(window_us * US)
    mv = min_move_ticks * TICK
    rows = []
    for side in ("bid", "ask"):
        npx = nbid if side == "bid" else nask
        ipx = ibid if side == "bid" else iask
        sgn = -1 if side == "bid" else 1          # direction of the NASDAQ move that exposes IEX
        old, new = npx[:-1], npx[1:]
        with np.errstate(invalid="ignore"):
            moved = sgn * (new - old) >= mv
        idx = np.flatnonzero(moved) + 1
        if start_ns is not None:
            idx = idx[nts[idx] >= start_ns]
        if end_ns is not None:
            idx = idx[nts[idx] < end_ns]
        # IEX state strictly before t0
        j = np.searchsorted(its, nts[idx], side="left") - 1
        keep = j >= 0
        idx, j = idx[keep], j[keep]
        p = ipx[j]
        with np.errstate(invalid="ignore"):
            exposed = sgn * (npx[idx] - p) > 0     # IEX bid above new NASDAQ bid / ask below new ask
        for i, jj, px in zip(idx[exposed], j[exposed], p[exposed]):
            t0 = int(nts[i])
            other = nask[i] if side == "bid" else nbid[i]
            crossed = (px >= other) if side == "bid" else (px <= other)
            # response: first IEX row at/after t0 that left p in the move's direction (or empty side)
            k = jj + 1
            t_resp, seq_resp, outcome = None, None, None
            n_end = np.searchsorted(nts, t0 + win, side="right")
            # first time NASDAQ returns to p or beyond (revert), after t0
            nn = np.arange(i + 1, n_end)
            with np.errstate(invalid="ignore"):
                rev = nn[sgn * (npx[nn] - px) <= 0]
            t_rev = int(nts[rev[0]]) if len(rev) else None
            while k < len(its) and its[k] <= t0 + win:
                v = ipx[k]
                if np.isnan(v) or sgn * (v - px) > 0:
                    t_resp, seq_resp = int(its[k]), int(iseq[k])
                    break
                k += 1
            if t_rev is not None and (t_resp is None or t_rev < t_resp):
                outcome, t_resp, seq_resp = "nasdaq_reverted", None, None
            elif t_resp is not None:
                outcome = "responded"
            elif len(its) == 0 or its[-1] < t0 + win:
                outcome = "data_end"
            else:
                outcome = "censored"
            rows.append(dict(
                t0_ns=t0, side=side, nasdaq_old_px=int(npx[i - 1]), nasdaq_new_px=int(npx[i]),
                move_ticks=int(abs(npx[i] - npx[i - 1]) // TICK), iex_exposed_px=int(px),
                crossed=bool(crossed), outcome=outcome,
                t_resp_ns=t_resp, resp_seq=seq_resp,
                lag_us=(t_resp - t0) / US if t_resp is not None else np.nan,
            ))
    ev = pd.DataFrame(rows, columns=["t0_ns", "side", "nasdaq_old_px", "nasdaq_new_px", "move_ticks",
                                     "iex_exposed_px", "crossed", "outcome", "t_resp_ns", "resp_seq",
                                     "lag_us"])
    # build nullable-int columns straight from Python ints: a DataFrame column of ints + None
    # is inferred as float64, which rounds ns timestamps
    for c in ("t_resp_ns", "resp_seq"):
        ev[c] = pd.array([r[c] for r in rows], dtype="Int64")
    ev["tie"] = ev["lag_us"] == 0
    ev["fast"] = ev["lag_us"] < SPEED_BUMP_US
    return ev.sort_values(["t0_ns", "side"], kind="stable").reset_index(drop=True)


def attribute(events: pd.DataFrame, labelled_orders: pd.DataFrame) -> pd.DataFrame:
    """Add resp_label / resp_group from the IEX order event(s) with the response seq.

    One message can produce several order rows (e.g. a batch at the same seq is not
    possible, but a clear is); the most informative label wins.
    """
    rank = ["execute", "dlimit_adjust", "dlimit_optin_cancel", "dlimit_optin_reprice", "cancel",
            "partial_cancel", "reprice_other", "size_increase", "modify_other", "clear", "add"]
    o = labelled_orders[["seq", "label"]].copy()
    o["r"] = o["label"].astype(str).map({k: i for i, k in enumerate(rank)})
    best = o.sort_values("r").drop_duplicates("seq")[["seq", "label"]].rename(
        columns={"seq": "resp_seq", "label": "resp_label"})
    best["resp_seq"] = best["resp_seq"].astype("Int64")
    out = events.merge(best, on="resp_seq", how="left")
    out["resp_label"] = out["resp_label"].astype("object")
    out["resp_group"] = out["resp_label"].map(LABEL_GROUP)
    return out


def summarize(events: pd.DataFrame) -> dict:
    r = events[events["outcome"] == "responded"]
    lag = r["lag_us"].to_numpy()
    q = (lambda x: float(np.quantile(lag, x))) if len(lag) else (lambda x: np.nan)
    out = {
        "events": int(len(events)),
        "crossed_events": int(events["crossed"].sum()),
        **{f"outcome_{k}": int(v) for k, v in events["outcome"].value_counts().items()},
        "responded_share": float(len(r) / len(events)) if len(events) else np.nan,
        "lag_us_p10": q(0.10), "lag_us_p25": q(0.25), "lag_us_p50": q(0.50),
        "lag_us_p75": q(0.75), "lag_us_p90": q(0.90),
        "fast_share_of_responses": float(r["fast"].mean()) if len(r) else np.nan,
        "tie_share_of_responses": float(r["tie"].mean()) if len(r) else np.nan,
    }
    return out


def fast_slow_table(events: pd.DataFrame) -> pd.DataFrame:
    """Q2 table: who moved the exposed quote, for responses < 350µs vs >= 350µs."""
    if "resp_group" not in events:
        return pd.DataFrame()
    r = events[(events["outcome"] == "responded") & events["resp_group"].notna()]
    if r.empty:
        return pd.DataFrame()
    r = r.assign(speed=np.where(r["fast"], "< 350µs", "≥ 350µs"))
    t = pd.crosstab(r["resp_group"], r["speed"], normalize="columns")
    t["n_all"] = r["resp_group"].value_counts()
    return t.sort_values("n_all", ascending=False)
