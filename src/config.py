"""Single source of truth for file paths.

Resolution order for each key:
  1. Environment variable (IEX_SPEED_RAW_DATA for raw_data_dir)
  2. config/config.local.yaml (gitignored, per machine)
  3. config/config.example.yaml (committed defaults)
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = REPO_ROOT / "config"
ENV_OVERRIDES = {"raw_data_dir": "IEX_SPEED_RAW_DATA"}


@lru_cache(maxsize=1)
def load_config() -> dict:
    cfg: dict = {}
    for name in ("config.example.yaml", "config.local.yaml"):
        path = CONFIG_DIR / name
        if path.exists():
            cfg.update(yaml.safe_load(path.read_text()) or {})
    for key, env in ENV_OVERRIDES.items():
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    return cfg


def _path(key: str) -> Path:
    p = Path(load_config()[key]).expanduser()
    return p if p.is_absolute() else REPO_ROOT / p


def raw_data_dir() -> Path:
    return _path("raw_data_dir")


def iex_deep_dir() -> Path:
    """IEX DEEP pcaps (data_feeds_YYYYMMDD_..._DEEP1.0.pcap.gz)."""
    return raw_data_dir() / load_config()["iex_deep_subdir"]


def iex_deep_file(date_yyyymmdd: str) -> Path:
    return iex_deep_dir() / f"data_feeds_{date_yyyymmdd}_{date_yyyymmdd}_IEXTP1_DEEP1.0.pcap.gz"


def xnas_day_dir(date_yyyymmdd: str) -> Path:
    """NASDAQ ITCH 10-minute .pcap.zst files for one day. Licensed: team-internal only, never public."""
    return raw_data_dir() / load_config()["xnas_subdir"] / date_yyyymmdd


def server_sizes(date_yyyymmdd: str) -> dict[str, int]:
    """File name -> size on the professor's server, from the YYYYMMDD_server_sizes.txt
    saved by the download script (inside or next to the NASDAQ day folder). Empty if
    there is no such file."""
    day = xnas_day_dir(date_yyyymmdd)
    for p in (day / f"{date_yyyymmdd}_server_sizes.txt", day.parent / f"{date_yyyymmdd}_server_sizes.txt"):
        if p.exists():
            out = {}
            for line in p.read_text().splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[1].isdigit():
                    out[parts[0]] = int(parts[1])
            return out
    return {}


def sample_data_dir() -> Path:
    return _path("sample_data_dir")


def parsed_data_dir() -> Path:
    return _path("parsed_data_dir")


def results_dir() -> Path:
    return _path("results_dir")
