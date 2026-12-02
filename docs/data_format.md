# Shared Data Format (v0.3)

The contract between the parsers (Aditi Bhatt, in her own repo) and the research/evaluation code in this repo (Yiqi (Yiqi Xu)).
**The source of truth is [`docs/data_format.md` in Aditi's parser repo](https://github.com/AditiB12/Cross-Venue-Quote-Propagation-and-the-Value-of-Speed-on-IEX/blob/main/docs/data_format.md).** This file mirrors it and adds notes for the research side. If the two ever disagree, hers wins and this file gets updated.

Strategy Studio tick files are a separate output with their own fixed format (`TextTickReader` / `DepthUpdateByPrice`) and are not covered here.

---

## 1. Files

```
{parsed_data_dir}/{venue}/{YYYYMMDD}/SPY_{table}.parquet
```

- `parsed_data_dir`: set in `config/config.local.yaml` (default `data/parsed`, gitignored). Never write parsed output into the raw OneDrive folder.
- Directory `venue` is lowercase (`iex`, `nasdaq`); the `venue` column inside the files is uppercase (`IEX`, `NASDAQ`).
- `table`: `orders`, `bbo`, `admin`. The parser writes CSV first; `scripts/to_parquet.py` in Aditi's repo converts it to typed Parquet (zstd).
- Read files with `src.research.schema.load_table(path, "orders" | "bbo")`. It keeps integer columns with nulls as nullable integers (the default pandas reader turns them into float64, which corrupts ns timestamps and order IDs) and casts the uint64 columns (`seq`, sizes, `flags`, `channel`, `session`) to int64. `order_id` stays uint64.

## 2. Conventions

| Item | Rule |
|---|---|
| Timestamps | Signed 64-bit integer **nanoseconds since Unix epoch, UTC**. Never convert to float. NASDAQ ITCH timestamps (ns since midnight, US Eastern) must be converted using the trade date. |
| Prices | Signed 64-bit integer, **price × 10,000** (5000100 = $500.01). No floats. |
| Side | `B` or `S`. For referenced orders it is recovered from book state. |
| Missing values | Empty in CSV, null in Parquet. |
| Empty book side | Null price, size 0. |

Three timestamps:
- `ts_exch_ns`: exchange message timestamp (event time). **Used for all cross-venue comparisons.**
- `ts_capture_ns`: packet capture time, converted to ns without adding precision.
- `ts_send_ns` (orders only): IEX-TP segment send time.

Exchange and capture timestamps mean different things; cross-venue comparison needs documented clock comparability.

## 3. Table `orders`

| Column | Meaning |
|---|---|
| `ts_exch_ns`, `ts_capture_ns`, `ts_send_ns` | See above |
| `venue`, `symbol` | `IEX` / `NASDAQ`, `SPY` |
| `event` | `add`, `modify`, `delete`, `execute`, `clear` (lowercase) |
| `order_id` | Unsigned 64-bit; null on `clear` |
| `side` | `B` / `S`; null on `clear` |
| `price`, `size` | Booking price and remaining size **before** the update; on `add`, the newly added values |
| `new_price`, `new_size` | Booking price and remaining size **after** the update; terminal orders have null price and size 0 |
| `flags` | Raw second byte; interpret by message type |
| `seq` | Transport message sequence |
| `message_type` | Original wire message type |
| `executed_size`, `execution_price` | Trade quantity and actual execution price. On non-execute rows `executed_size` is **0** (not null) and `execution_price` is null, so filter executions by `event == "execute"`, not by nulls |
| `channel`, `session` | Transport stream identity |

Rules that matter for the research:
- `clear` applies to all displayed orders in the symbol's book. Keep it when computing order fates.
- An execution can have a different price from the order's booking price.
- A `modify` replaces the total remaining quantity.
- **A `modify` or `delete` is not labeled as a customer action or a D-Limit action.** The DEEP+ spec allows both user and system causes, and modify flag bit 0 describes priority treatment, not the actor. Separating reprices from cancels is research work (Yiqi), not parser output.
- Rebuild books in `seq` order. Do not sort by timestamp before applying updates.

## 4. Table `bbo`

Columns: `ts_exch_ns`, `ts_capture_ns`, `venue`, `symbol`, `bid_px`, `bid_sz`, `ask_px`, `ask_sz`, `seq`.

- Sizes sum all displayed orders at the best price.
- A row is emitted when a best price or aggregate size changes.
- The CSV contains intermediate per-message changes; same-time messages may form one atomic exchange event. Collapse these before interpreting momentary spreads.

## 5. Table `admin`

Columns: `ts_exch_ns`, `ts_capture_ns`, `venue`, `symbol`, `message_type`, `flags`, `seq`. A minimal audit record of selected-symbol administrative, trade and trade-break messages. Halt/session state needs explicit filtering before strategy research.

## 6. Validation in this repo (`src/research/schema.py`)

Errors (file rejected):
- Missing columns or non-integer dtypes where integers are expected; nulls in non-nullable columns.
- `venue` not `IEX`/`NASDAQ`; `event` outside the five values; `side` not `B`/`S` on non-clear events; null `order_id` on non-clear events.
- Non-positive prices or negative sizes.
- `bbo`: `seq` not strictly increasing; empty side (null price) with non-zero size.
- `orders`: `seq` decreasing; `execute` without `executed_size`/`execution_price`.

Warnings (file accepted): `ts_exch_ns` decreasing; crossed book (`bid_px` > `ask_px`); `ts_capture_ns` earlier than `ts_exch_ns`, or (orders) `ts_send_ns` earlier than `ts_exch_ns`, which is physically impossible if the clocks are comparable.

## 7. Notes on the DEEP stand-in

Until DEEP+ data is available, `src/research/course_parser_io.py` builds a `bbo` table from the course parser's DEEP tick file (SPY, 2022-08-01). That file only keeps the IEX-TP packet send time, which is `ts_send_ns` in this format; the adapter uses it as a stand-in for `ts_exch_ns`. It carries no `orders` table.

## 8. Proposed DEEP tables `levels` and `trades` (draft, for Aditi)

Our 2025 IEX data is DEEP (price levels), so there is no `orders` table. Proposed files, same folder and conventions as above: `SPY_levels.parquet`, `SPY_trades.parquet`. Not yet in Aditi's format; once she agrees, hers wins.

`levels`: one row per DEEP Price Level Update (message types `8` buy, `5` sell).

| Column | Type | Null | Meaning |
|---|---|---|---|
| ts_exch_ns | int64 | no | message timestamp (event time) |
| ts_capture_ns | int64 | yes | packet capture time |
| ts_send_ns | int64 | yes | IEX-TP segment send time |
| venue, symbol | string | no | `IEX`, `SPY` |
| side | string | no | `B` / `S` |
| price | int64 | no | price × 10,000 |
| size | int64 | no | new total displayed size at that price (0 = level gone) |
| flags | int64 | no | DEEP event flag: 1 = event complete, 0 = mid-event (don't read a BBO from it) |
| seq | int64 | no | feed message sequence |
| message_type | string | no | `8` or `5` |

`trades`: one row per DEEP Trade Report (`T`).

| Column | Type | Null | Meaning |
|---|---|---|---|
| ts_exch_ns, ts_capture_ns, ts_send_ns, venue, symbol, seq | as above | | |
| price, size | int64 | no | execution price × 10,000, shares |
| trade_id | int64 | yes | IEX trade ID |
| sale_flags | int64 | yes | sale condition flags byte |
| message_type | string | no | `T` |

Validators: `schema.validate_levels`, `schema.validate_trades`. Until Aditi's DEEP decoder exists, two stand-ins build these tables:
- `scripts/iex_deep_extract.py` (`src/research/iex_deep.py`): reads the DEEP pcap directly, keeps event, send and capture times and the trade id. On 2022-08-01 it matches the course parser on every row (878,710 level updates, 10,526 trades) and runs in ~40 s. **Preferred.**
- `course_parser_io.levels_table` / `trades_table`: from the course tick file (send time stands in for event time, no trade id).

## 9. NASDAQ tables from the research-side extractor (stand-in)

`scripts/nasdaq_itch_extract.py` (`src/research/nasdaq_itch.py`) builds the SPY order book from the 10-minute ITCH 5.0 `.pcap.zst` files and writes `SPY_bbo.parquet` (format of §4) and `SPY_trades.parquet` (format of §8) under `{parsed_data_dir}/nasdaq/YYYYMMDD/`. **Licensed: team-internal only, never in this public repo.**
- `ts_exch_ns`: ITCH timestamp (ns since midnight New York) + that midnight in UTC ns. `ts_capture_ns` is null.
- One `bbo` row per nanosecond timestamp at which the best bid/ask ends up different (messages that share a timestamp, e.g. one sweep, count as one event). `seq` = index of the event's last SPY message in the day.
- `trades`: displayed executions (`E`, `C` printable), non-displayed trades (`P`) and crosses (`Q`); `trade_id` = ITCH match number.
- Checks on 2025-02-12: 8.16M SPY messages, no unknown order references, no duplicate adds, all 72,042 displayed executions at the top of their side when they happened, no crossed or locked rows.
Aditi's parser stays the source of truth and of the Strategy Studio tick files; this is for research and cross-checks.

## Changelog
- v0.1: first draft (Yiqi).
- v0.2: clarify that `ts_exch_ns` is the message event time, not the packet send time (Yiqi).
- v0.3: adopt Aditi's format as the source of truth: `ts_recv_ns` → `ts_capture_ns`, `px` → `price`, lowercase events with `clear`, uppercase venue, execution fields, empty side = null price + size 0 (Yiqi).
- v0.3.1: `executed_size` is 0 on non-execute rows; list all uint64 columns; warn on capture/send times before the exchange time (Yiqi).
- v0.4-draft: proposed DEEP `levels` and `trades` tables (§8), since Feb–Apr 2025 has DEEP only (Yiqi).
