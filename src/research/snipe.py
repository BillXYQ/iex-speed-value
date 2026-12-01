"""How long an improved IEX quote rests before another trader trades against it.

The professor's suggestion: a speed measurement that uses IEX data only. A new, better
IEX quote is visible on IEX's own feed at once (outbound latency is negligible after
the 2024 migration, 37 µs before it); a trader who reacts to it must send an order that
passes the 350 µs inbound delay. So the time from "improved quote added" to "first trade
against it" cannot be shorter than 350 µs plus the trader's own round trip, unless the
order was already on its way. No NASDAQ clock is involved.

Event: the IEX best bid (ask) moves to a better price than the row before (a new best
price was added). Outcome, whichever comes first while that price is still the best:
- sniped: a trade report at that price in an event that also reduces the displayed size
  at that price (someone traded against the resting quote);
- outbid: an even better price arrives on the same side;
- withdrawn: the price stops being the best without a trade (cancelled, or moved away);
- censored: the data (or the analysis window) ends first.
With DEEP only we can't tell whether the sniper sent a new order or modified a resting
one (that needs DEEP+ order IDs).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .quote_lags import _level_series, _size

TICK = 100          # $0.01 at PRICE_SCALE 10,000
US = 1_000          # ns per µs


def improved_quotes(bbo: pd.DataFrame, levels: pd.DataFrame, trades: pd.DataFrame,
                    window_us: float = 1_000_000) -> pd.DataFrame:
    """One row per improved IEX best price, with its outcome and time to outcome."""
    series = _level_series(levels)
    tr = trades[trades["message_type"] == "T"] if "message_type" in trades else trades
    by_px: dict[int, np.ndarray] = {int(p): g["ts_exch_ns"].to_numpy("int64")
                                    for p, g in tr.sort_values("ts_exch_ns").groupby("price")}
    ts = bbo["ts_exch_ns"].to_numpy("int64")
    win = int(window_us * US)
    rows = []
    for side, col, sz_col, better in (("bid", "bid_px", "bid_sz", 1), ("ask", "ask_px", "ask_sz", -1)):
        px = bbo[col].to_numpy(dtype="float64", na_value=np.nan)
        sz = bbo[sz_col].to_numpy("int64")
        lside = "B" if side == "bid" else "S"
        with np.errstate(invalid="ignore"):
            improved = np.flatnonzero(better * (px[1:] - px[:-1]) > 0) + 1
            changed = np.flatnonzero(~((px[1:] == px[:-1]) | (np.isnan(px[1:]) & np.isnan(px[:-1])))) + 1
        for i in improved:
            p, t_add = int(px[i]), int(ts[i])
            c = np.searchsorted(changed, i, side="right")
            k = int(changed[c]) if c < len(changed) else None
            t_end = int(ts[k]) if k is not None else int(ts[-1])
            t_cap = t_add + win
            outcome, t_out = None, None
            cand = by_px.get(p)
            if cand is not None:
                j = np.searchsorted(cand, t_add, side="left")
                while j < len(cand) and cand[j] <= min(t_end, t_cap):
                    t = int(cand[j])
                    if _size(series, lside, p, t, False) > _size(series, lside, p, t, True):
                        outcome, t_out = "sniped", t
                        break
                    j += 1
            if outcome is None:
                if k is not None and t_end <= t_cap:
                    nxt = px[k]
                    outcome = "outbid" if (not np.isnan(nxt) and better * (nxt - p) > 0) else "withdrawn"
                    t_out = t_end
                else:
                    outcome, t_out = "censored", min(t_end, t_cap)
            rows.append((t_add, side, p, int(round(better * (px[i] - px[i - 1]) / TICK)), int(sz[i]),
                         outcome, t_out, (t_out - t_add) / US))
    out = pd.DataFrame(rows, columns=["t_add_ns", "side", "price", "improve_ticks", "size_shown",
                                      "outcome", "t_out_ns", "time_us"])
    out["snipe_us"] = out["time_us"].where(out["outcome"] == "sniped")
    return out.sort_values("t_add_ns", kind="stable").reset_index(drop=True)


def summarize(ev: pd.DataFrame, horizons_us=(350, 500, 1_000, 10_000), lo_us: int = 380,
              hi_us: int = 650, step_us: int = 10) -> dict:
    """Counts, outcome shares, share sniped within each horizon (cumulative incidence: the
    other outcomes compete), and where the snipe-time histogram peaks."""
    n = len(ev)
    s = ev["snipe_us"].dropna().to_numpy()
    out = {"improvements": n, "sniped": int(len(s))}
    for o in ("sniped", "outbid", "withdrawn", "censored"):
        out[f"share_{o}"] = float((ev["outcome"] == o).mean()) if n else np.nan
    for h in horizons_us:
        out[f"sniped_within_{h}us"] = float((s <= h).sum() / n) if n else np.nan
    if len(s):
        out["snipe_us_p10"], out["snipe_us_p50"] = (float(np.percentile(s, q)) for q in (10, 50))
        out["share_of_snipes_under_350us"] = float((s < 350).mean())
        bins = np.arange(lo_us, hi_us + step_us, step_us)
        h, _ = np.histogram(s, bins=bins)
        out["peak_bin_us"] = float(bins[int(h.argmax())]) if h.sum() else np.nan
    return out
