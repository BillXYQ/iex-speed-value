"""Downloads are checked against the server's size list before anything is parsed."""

import importlib.util
from pathlib import Path

from src import config

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def fresh_config():
    config.load_config.cache_clear()  # the raw-data path comes from the env var set in each test
    yield
    config.load_config.cache_clear()


def _script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_nasdaq_files_checked_against_server_list(tmp_path, monkeypatch):
    monkeypatch.setenv("IEX_SPEED_RAW_DATA", str(tmp_path))
    day = tmp_path / "data" / "xnas" / "20250407"
    day.mkdir(parents=True)
    names = {"ny4-xnas-tvitch-a-20250407T000000.pcap.zst": 5,   # previous evening (New York 4/6): ignored
             "ny4-xnas-tvitch-a-20250407T133000.pcap.zst": 10,  # complete
             "ny4-xnas-tvitch-a-20250407T134000.pcap.zst": 20,  # incomplete on disk
             "ny4-xnas-tvitch-a-20250407T135000.pcap.zst": 30}  # missing on disk
    (day / "20250407_server_sizes.txt").write_text(
        "".join(f"{n} {s}\n" for n, s in names.items()) + "data_feeds_20250407_20250407_IEXTP1_DEEP1.0.pcap.gz 99\n")
    for n, size in list(names.items())[:3]:
        (day / n).write_bytes(b"x" * (size if "134000" not in n else 7))
    mod = _script("nasdaq_itch_extract")
    good, problems = mod.check_against_server("20250407", mod.day_files("20250407"))
    assert [f.name for f in good] == ["ny4-xnas-tvitch-a-20250407T133000.pcap.zst"]
    assert problems == ["incomplete ny4-xnas-tvitch-a-20250407T134000.pcap.zst: 7 of 20 bytes",
                        "missing ny4-xnas-tvitch-a-20250407T135000.pcap.zst (30 bytes)"]
    assert config.server_sizes("20250407")["data_feeds_20250407_20250407_IEXTP1_DEEP1.0.pcap.gz"] == 99


def test_no_server_list_is_only_a_warning(tmp_path, monkeypatch):
    monkeypatch.setenv("IEX_SPEED_RAW_DATA", str(tmp_path))
    day = tmp_path / "data" / "xnas" / "20250407"
    day.mkdir(parents=True)
    (day / "ny4-xnas-tvitch-a-20250407T133000.pcap.zst").write_bytes(b"x")
    mod = _script("nasdaq_itch_extract")
    good, problems = mod.check_against_server("20250407", mod.day_files("20250407"))
    assert len(good) == 1 and problems[0].startswith("warning")
