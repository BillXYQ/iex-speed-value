"""Order-event labels and order lives on a hand-built DEEP+ scenario."""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.research.order_fates import fate_summary, label_counts, label_events, order_lives
from src.research.schema import ORDER_COLUMNS, validate_orders

T0 = 1_740_000_000_123_456_789  # odd ns value: catches any float round-trip
MS = 1_000_000
P = lambda dollars: round(dollars * 10_000)  # noqa: E731


def row(seq, t_ms, event, oid, side, price=None, size=None, new_price=None, new_size=0,
        flags=0, executed=0, exec_px=None):
    return dict(ts_exch_ns=T0 + int(t_ms * MS), ts_capture_ns=T0 + int(t_ms * MS) + 20_000,
                venue="IEX", symbol="SPY", event=event, order_id=oid, side=side,
                price=price, size=size, new_price=new_price, new_size=new_size, flags=flags,
                seq=seq, message_type={"add": "a", "modify": "M", "delete": "R",
                                       "execute": "L", "clear": "C"}[event],
                executed_size=executed, execution_price=exec_px,
                ts_send_ns=T0 + int(t_ms * MS), channel=1, session=1)


def scenario() -> pd.DataFrame:
    b0, b1, a0, a1, a2 = P(500.00), P(499.99), P(500.01), P(500.02), P(499.98)
    rows = [
        row(1, 0, "add", 1, "B", b0, 100, b0, 100, flags=56),
        row(2, 0, "add", 2, "B", b0, 200, b0, 200, flags=56),
        row(3, 0, "add", 3, "S", a0, 100, a0, 100, flags=53),
        row(4, 0, "add", 4, "B", b1, 300, b1, 300, flags=56),
        # CQI on the bid: both D-Limit bids move one tick back at the same timestamp
        row(5, 1, "modify", 1, "B", b0, 100, b1, 100, flags=0),
        row(6, 1, "modify", 2, "B", b0, 200, b1, 200, flags=0),
        # 10 ms later: opt-in reprice for order 1, opt-in cancel for order 2
        row(7, 11, "modify", 1, "B", b1, 100, b0, 100, flags=0),
        row(8, 11, "delete", 2, "B", b1, 200, None, 0),
        # user cuts order 4 from 300 to 100, keeping priority
        row(9, 20, "modify", 4, "B", b1, 300, b1, 100, flags=1),
        # a single ask moves one tick back: D-Limit only if the NBBO test is on
        row(10, 25, "modify", 3, "S", a0, 100, a1, 100, flags=0),
        row(11, 30, "execute", 3, "S", a1, 100, a1, 50, executed=50, exec_px=a1),
        row(12, 31, "execute", 3, "S", a1, 50, None, 0, executed=50, exec_px=a1),
        row(13, 40, "delete", 4, "B", b1, 100, None, 0),
        # order ID 2 is reused for a new order, then its size goes up
        row(14, 45, "add", 2, "B", a2, 100, a2, 100, flags=56),
        row(15, 46, "modify", 2, "B", a2, 100, a2, 200, flags=0),
        row(16, 50, "clear", None, None),
    ]
    df = pd.DataFrame(rows)
    return df.astype({c: t for c, (t, _) in ORDER_COLUMNS.items()})[list(ORDER_COLUMNS)]


NBBO = pd.DataFrame({"ts_exch_ns": [T0 - MS], "bid_px": [P(500.00)], "ask_px": [P(500.01)]})


def test_scenario_is_valid():
    assert validate_orders(scenario()).ok


def test_labels_with_batch_and_nbbo():
    lab = label_events(scenario(), NBBO)
    assert lab["label"].astype(str).tolist() == [
        "add", "add", "add", "add",
        "dlimit_adjust", "dlimit_adjust",
        "dlimit_optin_reprice", "dlimit_optin_cancel",
        "partial_cancel",
        "dlimit_adjust_single",   # single move one tick beyond the NBO: low confidence
        "execute", "execute",
        "cancel",
        "add", "size_increase",
        "clear",
    ]
    assert lab["life"].tolist()[13] == 2  # reused order ID starts life 2
    assert label_counts(lab).sum() == len(lab)


def test_sensitivity_switches():
    lab = label_events(scenario(), None)  # batch test only: no low-confidence tier
    assert lab.loc[9, "label"] == "reprice_other"
    assert lab.loc[4, "label"] == "dlimit_adjust"

    lab = label_events(scenario(), None, use_batch=False)  # no evidence at all
    assert lab.loc[[4, 5, 6, 7], "label"].astype(str).tolist() == [
        "reprice_other", "reprice_other", "reprice_other", "cancel"]

    lab = label_events(scenario(), NBBO, optin_ms=5, tol_ms=1)  # window misses the 10 ms follow-ups
    assert lab.loc[[6, 7], "label"].astype(str).tolist() == ["reprice_other", "cancel"]


def test_order_lives():
    lives = order_lives(label_events(scenario(), NBBO)).set_index(["order_id", "life"])
    assert len(lives) == 5

    o1 = lives.loc[(1, 1)]
    assert o1["end_reason"] == "cleared" and o1["n_dlimit_adjust"] == 1
    assert o1["first_dlimit_ts_ns"] == T0 + 1 * MS  # exact ns, no float rounding
    assert o1["lifetime_us"] == 50_000.0

    assert lives.loc[(2, 1), "end_reason"] == "dlimit_optin_cancel"
    assert lives.loc[(2, 2), "end_reason"] == "cleared"
    assert lives.loc[(2, 2), "add_price"] == P(499.98)

    o3 = lives.loc[(3, 1)]
    assert o3["end_reason"] == "executed" and o3["executed_shares"] == 100 and o3["n_executions"] == 2
    assert o3["lifetime_us"] == 31_000.0

    o4 = lives.loc[(4, 1)]
    assert o4["end_reason"] == "cancel" and o4["n_partial_cancel"] == 1

    assert lives.loc[(3, 1), "n_dlimit_single"] == 1 and lives.loc[(3, 1), "dlimit_touch"] == "dlimit_single_only"
    s = fate_summary(lives.reset_index())
    assert s.loc["All", "dlimit_batch"] == 2 and s.loc["All", "dlimit_single_only"] == 1
    assert s.loc["All", "not_adjusted"] == 2


def test_open_orders_run_to_session_end():
    df = scenario().iloc[:4]  # only the adds
    lives = order_lives(label_events(df), session_end_ns=T0 + 100 * MS)
    assert (lives["end_reason"] == "open").all()
    assert (lives["lifetime_us"] == 100_000.0).all()


def test_batch_window_groups_near_simultaneous_moves():
    """If one Signal determination stamps its modifies a few hundred ns apart,
    exact-timestamp grouping misses the batch; a small window catches it."""
    df = scenario()
    df.loc[5, "ts_exch_ns"] = df.loc[4, "ts_exch_ns"] + 300          # second modify 300 ns later
    assert label_events(df).loc[[4, 5], "label"].astype(str).tolist() == ["reprice_other"] * 2
    lab = label_events(df, batch_window_ns=1_000)
    assert lab.loc[[4, 5], "label"].astype(str).tolist() == ["dlimit_adjust"] * 2
