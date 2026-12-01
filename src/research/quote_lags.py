"""Q1/Q2: how fast IEX's exposed quote follows a NASDAQ move, and who moved it.

Works on two `bbo` tables (Aditi's format), so it runs on DEEP+, DEEP, TOPS or
TAQ-derived quotes alike. With a labelled DEEP+ `orders` table (order_fates.
label_events) each response is also attributed to the order event that caused it,
joined on `seq` (the IEX bbo row carries the seq of the message that changed it).

Event (per side): NASDAQ best bid falls by >= min_move ticks to b_new, and IEX's best
bid p is above b_new, i.e. IEX is left alone at a stale, too-high bid. Mirror image
on the ask side (NASDAQ ask rises, IEX ask below it).

Reference time. IEX's Signal is predictive, so a D-Limit reprice can happen *before*
the NASDAQ move. p is therefore taken from IEX's quote at t_ref = t0 - pre_window_us
(`ref = "pre"`). If IEX was not exposed then but is just before t0, p is IEX's quote
just before t0 and the search starts at t0 (`ref = "t0"`, the original definition).
Lags are measured from t0 and can be negative (IEX left before NASDAQ moved).

Response: the first IEX bbo row after the reference time where IEX's best price on
that side has left p in the direction of the move (bid < p, ask > p) or the side is
empty. Rows sharing a timestamp are scanned in seq order, so the response seq is the
message that actually moved the quote. Outcomes: responded; nasdaq_reverted (NASDAQ
came back to p or beyond first); censored (no response within window_us after t0);
data_end (data ended inside the window).

Flags: `first_exposure` is False when NASDAQ was already through p before this move
(a repeat of an earlier event on the same stale quote). `locked` / `crossed`: the
stale IEX quote equals / is strictly through the NASDAQ opposite side (only crossed
is takeable for a profit before fees).

Statistics: `survival` is a Kaplan-Meier curve of "IEX still at the stale price"
against time since t0, treating reverts, window ends and data ends as censoring, so
quantiles are not biased toward fast responses by dropping the slow ones.

Builds on Aditi's research/quote_lags.py (same event idea). Cross-venue lags depend
on how well the two exchanges' clocks agree.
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
    "dlimit_adjust": "IEX D-Limit reprice (batch)",
    "dlimit_adjust_single": "IEX D-Limit reprice? (single, low confidence)",
    "dlimit_optin_reprice": "IEX D-Limit opt-in",
    "dlimit_optin_cancel": "IEX D-Limit opt-in",
    "cancel": "cancel", "partial_cancel": "cancel",
    "reprice_other": "other reprice", "modify_other": "other reprice", "size_increase": "other reprice",
    "execute": "executed (sniped)", "clear": "book cleared", "add": "other",
}

SPEED_BUCKETS = ["before NASDAQ (< 0)", "0 to < 350µs", "≥ 350µs"]


def _arrays(bbo: pd.DataFrame, dedupe: bool):
    """Sorted arrays. dedupe=True keeps only the last row per timestamp (state after
    all messages at that ns); used for NASDAQ, where same-ns intermediate states would
    create spurious moves. IEX keeps every row so responses get the right seq."""
    b = bbo.sort_values(["ts_exch_ns", "seq"], kind="stable")
    if dedupe:
        b = b.drop_duplicates("ts_exch_ns", keep="last")
    f = lambda c: b[c].astype("Float64").to_numpy(dtype="float64", na_value=np.nan)  # noqa: E731
    return b["ts_exch_ns"].to_numpy("int64"), f("bid_px"), f("ask_px"), b["seq"].to_numpy("int64")


def find_events(nasdaq_bbo: pd.DataFrame, iex_bbo: pd.DataFrame, *, min_move_ticks: int = 1,
                window_us: float = 5_000, pre_window_us: float = 1_000,
                start_ns: int | None = None, end_ns: int | None = None) -> pd.DataFrame:
    """One row per (NASDAQ move, side) that leaves an IEX quote exposed."""
    nts, nbid, nask, _ = _arrays(nasdaq_bbo, dedupe=True)
    its, ibid, iask, iseq = _arrays(iex_bbo, dedupe=False)
    win, pre = int(window_us * US), int(pre_window_us * US)
    mv = min_move_ticks * TICK
    rows = []
    for side in ("bid", "ask"):
        npx = nbid if side == "bid" else nask
        ipx = ibid if side == "bid" else iask
        sgn = -1 if side == "bid" else 1          # direction of the NASDAQ move that exposes IEX
        with np.errstate(invalid="ignore"):
            moved = sgn * (npx[1:] - npx[:-1]) >= mv
        idx = np.flatnonzero(moved) + 1
        if start_ns is not None:
            idx = idx[nts[idx] >= start_ns]
        if end_ns is not None:
            idx = idx[nts[idx] < end_ns]
        for i in idx:
            t0 = int(nts[i])
            new, old = npx[i], npx[i - 1]
            # IEX quote at t_ref (inclusive) and just before t0
            j_ref = np.searchsorted(its, t0 - pre, side="right") - 1
            j_now = np.searchsorted(its, t0, side="left") - 1
            p_ref = ipx[j_ref] if j_ref >= 0 else np.nan
            p_now = ipx[j_now] if j_now >= 0 else np.nan
            if pre > 0 and not np.isnan(p_ref) and sgn * (new - p_ref) > 0:
                ref, px, k = "pre", p_ref, j_ref + 1
            elif not np.isnan(p_now) and sgn * (new - p_now) > 0:
                ref, px, k = "t0", p_now, j_now + 1
            else:
                continue
            other = nask[i] if side == "bid" else nbid[i]
            through = sgn * (other - px)               # > 0 crossed, == 0 locked (in price units)
            first = bool(not (sgn * (old - px) > 0))   # NASDAQ was not already through p

            t_resp = seq_resp = None
            while k < len(its) and its[k] <= t0 + win:
                v = ipx[k]
                if np.isnan(v) or sgn * (v - px) > 0:
                    t_resp, seq_resp = int(its[k]), int(iseq[k])
                    break
                k += 1
            # first time NASDAQ returns to p or beyond after t0 (only matters if IEX had not left yet)
            n_end = np.searchsorted(nts, t0 + win, side="right")
            nn = np.arange(i + 1, n_end)
            with np.errstate(invalid="ignore"):
                rev = nn[sgn * (npx[nn] - px) <= 0]
            t_rev = int(nts[rev[0]]) if len(rev) else None
            data_end = len(its) == 0 or its[-1] < t0 + win
            if t_resp is not None and (t_rev is None or t_resp <= t_rev):
                outcome, t_stop = "responded", t_resp
            elif t_rev is not None:
                outcome, t_stop, t_resp, seq_resp = "nasdaq_reverted", t_rev, None, None
            elif data_end:
                outcome, t_stop = "data_end", max(int(its[-1]) if len(its) else t0, t0)
            else:
                outcome, t_stop = "censored", t0 + win
            rows.append(dict(
                t0_ns=t0, side=side, ref=ref, nasdaq_old_px=int(old), nasdaq_new_px=int(new),
                move_ticks=int(abs(new - old) // TICK), iex_exposed_px=int(px),
                first_exposure=first, locked=bool(through == 0), crossed=bool(through > 0),
                outcome=outcome, t_resp_ns=t_resp, resp_seq=seq_resp,
                lag_us=(t_resp - t0) / US if t_resp is not None else np.nan,
                time_us=(t_stop - t0) / US,   # response or censoring time, for survival
            ))
    cols = ["t0_ns", "side", "ref", "nasdaq_old_px", "nasdaq_new_px", "move_ticks", "iex_exposed_px",
            "first_exposure", "locked", "crossed", "outcome", "t_resp_ns", "resp_seq", "lag_us", "time_us"]
    ev = pd.DataFrame(rows, columns=cols)
    # build nullable-int columns straight from Python ints: a DataFrame column of ints + None
    # is inferred as float64, which rounds ns timestamps
    for c in ("t_resp_ns", "resp_seq"):
        ev[c] = pd.array([r[c] for r in rows], dtype="Int64")
    ev["tie"] = ev["lag_us"] == 0
    ev["early"] = ev["lag_us"] < 0
    ev["fast"] = ev["lag_us"] < SPEED_BUMP_US
    speed = np.select([ev["lag_us"] < 0, ev["lag_us"] < SPEED_BUMP_US, ev["lag_us"] >= SPEED_BUMP_US],
                      SPEED_BUCKETS, default="")
    ev["speed"] = pd.Categorical(np.where(speed == "", None, speed), categories=SPEED_BUCKETS)
    return ev.sort_values(["t0_ns", "side"], kind="stable").reset_index(drop=True)


def add_busy_columns(events: pd.DataFrame, nasdaq_bbo: pd.DataFrame, iex_bbo: pd.DataFrame) -> pd.DataFrame:
    """How busy each venue's top of book was just before the NASDAQ move.

    nas_gap_us / iex_gap_us = time from that venue's last best bid/offer update (price
    or size, any side) strictly before t0 to t0; NaN if there was none that day.
    An event is "quiet at W µs" when both gaps are >= W: nothing moved on either venue
    in the W µs before the NASDAQ move, so the IEX response can't be a reaction to an
    earlier quote change on these two venues (it can still follow other venues or ES).
    """
    out = events.copy()
    t0 = out["t0_ns"].to_numpy("int64")
    for name, bbo in (("nas", nasdaq_bbo), ("iex", iex_bbo)):
        ts = bbo["ts_exch_ns"].to_numpy("int64")
        i = np.searchsorted(ts, t0, side="left") - 1
        gap = np.where(i >= 0, (t0 - ts[np.maximum(i, 0)]) / US, np.nan)
        out[f"{name}_gap_us"] = gap
    return out


def quiet_mask(events: pd.DataFrame, window_us: float) -> pd.Series:
    """Events with no top-of-book update on either venue in the window_us before t0."""
    return (events["nas_gap_us"] >= window_us) & (events["iex_gap_us"] >= window_us)


def attribute(events: pd.DataFrame, labelled_orders: pd.DataFrame) -> pd.DataFrame:
    """Add resp_label / resp_group from the IEX order event(s) with the response seq.

    One message can produce several order rows (e.g. a clear); the most informative
    label wins.
    """
    rank = ["execute", "dlimit_adjust", "dlimit_adjust_single", "dlimit_optin_cancel",
            "dlimit_optin_reprice", "cancel", "partial_cancel", "reprice_other", "size_increase",
            "modify_other", "clear", "add"]
    o = labelled_orders[["seq", "label"]].copy()
    o["r"] = o["label"].astype(str).map({k: i for i, k in enumerate(rank)})
    best = o.sort_values("r").drop_duplicates("seq")[["seq", "label"]].rename(
        columns={"seq": "resp_seq", "label": "resp_label"})
    best["resp_seq"] = best["resp_seq"].astype("Int64")
    out = events.merge(best, on="resp_seq", how="left")
    out["resp_label"] = out["resp_label"].astype("object")
    out["resp_group"] = out["resp_label"].map(LABEL_GROUP)
    return out


def survival(events: pd.DataFrame) -> pd.DataFrame:
    """Kaplan-Meier estimate of P(IEX still at the stale price at time t after t0).

    Responses are 'deaths' at lag_us; reverts, window ends and data ends are censored
    at time_us. Returns columns time_us, at_risk, responded, survival (step function).
    """
    if events.empty:
        return pd.DataFrame(columns=["time_us", "at_risk", "responded", "survival"])
    t = events["time_us"].to_numpy(float)
    d = (events["outcome"] == "responded").to_numpy()
    order = np.argsort(t, kind="stable")
    t, d = t[order], d[order]
    times = np.unique(t[d])
    at_risk = len(t) - np.searchsorted(t, times, side="left")
    deaths = np.array([int(((t == x) & d).sum()) for x in times])
    s = np.cumprod(1 - deaths / at_risk)
    return pd.DataFrame({"time_us": times, "at_risk": at_risk, "responded": deaths, "survival": s})


def survival_at(km: pd.DataFrame, t_us) -> np.ndarray:
    """Survival probability at the given times (1 before the first response)."""
    t_us = np.atleast_1d(np.asarray(t_us, float))
    if km.empty:
        return np.ones_like(t_us)
    i = np.searchsorted(km["time_us"].to_numpy(), t_us, side="right") - 1
    return np.where(i >= 0, km["survival"].to_numpy()[np.maximum(i, 0)], 1.0)


def km_quantile(km: pd.DataFrame, q: float) -> float:
    """Time by which a share q of stale quotes has been removed (NaN if not reached)."""
    hit = km[km["survival"] <= 1 - q + 1e-12]
    return float(hit["time_us"].iloc[0]) if len(hit) else np.nan


def summarize(events: pd.DataFrame) -> dict:
    r = events[events["outcome"] == "responded"]
    km = survival(events)
    out = {
        "events": int(len(events)),
        "first_exposure_events": int(events["first_exposure"].sum()),
        "locked_events": int(events["locked"].sum()),
        "crossed_events": int(events["crossed"].sum()),
        **{f"outcome_{k}": int(v) for k, v in events["outcome"].value_counts().items()},
        "responded_share": float(len(r) / len(events)) if len(events) else np.nan,
        # Kaplan-Meier quantiles: not biased by dropping slow (censored) events
        **{f"km_lag_us_p{int(q * 100)}": km_quantile(km, q) for q in (0.10, 0.25, 0.50, 0.75, 0.90)},
        # share of stale quotes still there when a taker with reaction latency L arrives (L + 350µs)
        **{f"still_stale_at_L{L}": float(survival_at(km, L + SPEED_BUMP_US)[0]) for L in (0, 100, 350, 1000)},
        "early_share_of_responses": float(r["early"].mean()) if len(r) else np.nan,
        "fast_share_of_responses": float(r["fast"].mean()) if len(r) else np.nan,
        "tie_share_of_responses": float(r["tie"].mean()) if len(r) else np.nan,
        # conditional on responding (biased toward fast; kept for comparison only)
        "cond_lag_us_p50": float(r["lag_us"].median()) if len(r) else np.nan,
    }
    return out


def fast_slow_table(events: pd.DataFrame) -> pd.DataFrame:
    """Q2 table: who moved the exposed quote, by speed bucket (shares within each bucket)."""
    if "resp_group" not in events:
        return pd.DataFrame()
    r = events[(events["outcome"] == "responded") & events["resp_group"].notna()]
    if r.empty:
        return pd.DataFrame()
    t = pd.crosstab(r["resp_group"], r["speed"], normalize="columns")
    t = t.reindex(columns=[c for c in SPEED_BUCKETS if c in t.columns])
    t["n_all"] = r["resp_group"].value_counts()
    return t.sort_values("n_all", ascending=False)


def timing_by_group(events: pd.DataFrame) -> pd.DataFrame:
    """Lag distribution per responder type (placebo check for the 350µs argument).

    If plain cancels also pile up below 350µs, customers are reacting to something
    earlier than this NASDAQ move (ES futures, Arca, Cboe) or the clocks are off, so
    "fast" cannot be read as "IEX-initiated".
    """
    if "resp_group" not in events:
        return pd.DataFrame()
    r = events[(events["outcome"] == "responded") & events["resp_group"].notna()]
    if r.empty:
        return pd.DataFrame()
    g = r.groupby("resp_group")["lag_us"]
    t = pd.DataFrame({
        "n": g.size(),
        "p25_us": g.quantile(0.25), "p50_us": g.median(), "p75_us": g.quantile(0.75),
        "share_before_nasdaq": g.apply(lambda x: float((x < 0).mean())),
        "share_under_350us": g.apply(lambda x: float((x < SPEED_BUMP_US).mean())),
    })
    return t.sort_values("n", ascending=False)


# ---------------------------------------------------------------------------
# DEEP (price levels only): attribute responses by what happened to the level
# ---------------------------------------------------------------------------

LEVEL_GROUP = {
    "executed": "executed (sniped)",
    "shift_one_tick": "level moved 1 tick back (D-Limit-like)",
    "removed": "level removed (cancel-like)",
    "unclear": "unclear",
}


def _level_series(levels: pd.DataFrame) -> dict:
    """{(side, price): (ts array, size array)} in time/seq order."""
    lv = levels.sort_values(["ts_exch_ns", "seq"], kind="stable")
    out = {}
    for (side, px), g in lv.groupby(["side", "price"], sort=False):
        out[(side, int(px))] = (g["ts_exch_ns"].to_numpy("int64"), g["size"].to_numpy("int64"))
    return out


def _size(series: dict, side: str, px: int, t: int, inclusive: bool) -> int:
    s = series.get((side, px))
    if s is None:
        return 0
    i = np.searchsorted(s[0], t, side="right" if inclusive else "left") - 1
    return int(s[1][i]) if i >= 0 else 0


def attribute_levels(events: pd.DataFrame, levels: pd.DataFrame, trades: pd.DataFrame,
                     majority: float = 0.5) -> pd.DataFrame:
    """Q2 without order IDs (DEEP): classify each response by the size changes in the
    IEX event at the response timestamp.

    For a stale bid at p (ask: mirror image), with q = p - 1 tick:
      removed  = size at p just before the event - size at p after it
      traded   = trade-report size at price p in the same event (same ts_exch_ns)
      moved_in = increase of the size at q in the same event
    resp_label = executed        if min(traded, removed) >= majority * removed
                 shift_one_tick  elif min(moved_in, removed - traded) >= majority * removed
                 removed         elif removed > 0
                 unclear         otherwise (e.g. the level changed in another event)
    `shift_one_tick` matches a D-Limit adjustment (1 MPV behind the unstable level) but
    also a user cancel/replace one tick back, so it is an upper bound on D-Limit, like
    the timing argument. Size and trade columns are kept for sensitivity checks.
    """
    series = _level_series(levels)
    tr = trades.groupby(["ts_exch_ns", "price"])["size"].sum().to_dict() if len(trades) else {}
    rows = []
    for e in events.itertuples(index=False):
        if e.outcome != "responded":
            rows.append((pd.NA, pd.NA, pd.NA, None))
            continue
        side = "B" if e.side == "bid" else "S"
        p = int(e.iex_exposed_px)
        q = p - TICK if side == "B" else p + TICK
        t = int(e.t_resp_ns)
        removed = _size(series, side, p, t, False) - _size(series, side, p, t, True)
        moved_in = max(_size(series, side, q, t, True) - _size(series, side, q, t, False), 0)
        traded = int(tr.get((t, p), 0))
        if removed > 0 and min(traded, removed) >= majority * removed:
            label = "executed"
        elif removed > 0 and min(moved_in, removed - min(traded, removed)) >= majority * removed:
            label = "shift_one_tick"
        elif removed > 0:
            label = "removed"
        else:
            label = "unclear"
        rows.append((removed, traded, moved_in, label))
    out = events.copy()
    out["level_removed"] = pd.array([r[0] for r in rows], dtype="Int64")
    out["level_traded"] = pd.array([r[1] for r in rows], dtype="Int64")
    out["next_level_added"] = pd.array([r[2] for r in rows], dtype="Int64")
    out["resp_label"] = pd.Series([r[3] for r in rows], index=out.index, dtype="object")
    out["resp_group"] = out["resp_label"].map(LEVEL_GROUP)
    return out
