"""load_table keeps ns timestamps exact, keeps nulls, and shares text values."""

import numpy as np
import pandas as pd

from src.research.schema import load_table


def test_load_table_exact_ints_nulls_and_shared_strings(tmp_path):
    bbo = pd.DataFrame({"ts_exch_ns": np.array([1739370600000000123, 1739370600000000999], "int64"),
                        "ts_capture_ns": pd.array([pd.NA, 1739370600000001001], dtype="Int64"),
                        "venue": ["NASDAQ", "NASDAQ"], "symbol": ["SPY", "SPY"],
                        "bid_px": pd.array([5000000, pd.NA], dtype="Int64"), "bid_sz": [100, 0],
                        "ask_px": pd.array([5000100, 5000200], dtype="Int64"), "ask_sz": [200, 300], "seq": [1, 2]})
    bbo.to_parquet(tmp_path / "b.parquet", index=False)
    x = load_table(tmp_path / "b.parquet", "bbo")
    assert x["ts_exch_ns"].tolist() == [1739370600000000123, 1739370600000000999]
    assert x["ts_capture_ns"].isna().tolist() == [True, False] and int(x["ts_capture_ns"].iloc[1]) == 1739370600000001001
    assert x["bid_px"].isna().tolist() == [False, True]
    assert x["venue"].dtype == object and x["venue"].iloc[0] is x["venue"].iloc[1]  # one shared string
    assert str(x["bid_sz"].dtype) == "int64" and str(x["bid_px"].dtype) == "Int64"
