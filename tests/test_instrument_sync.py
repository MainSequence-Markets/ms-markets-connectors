from uuid import uuid4

import pytest

from ms_markets_connectors.services.instrument_sync import (
    ensure_catalog_rows,
    held_perpetuals,
    perpetual_universe,
)


def test_native_ordinal_is_assigned_before_filtering():
    universe = perpetual_universe([("OLD", 0, True), ("kABC", 1, False), ("XYZ", 4, False)])
    held = held_perpetuals(universe, {"OLD": "0", "kABC": "-1.100", "XYZ": "0.001"})
    assert [row.native_id for row in held.values()] == [1, 2]
    for key, size in [("OLD", "1"), ("KABC", "1"), ("XYZ", "0.00001"), ("XYZ", "NaN")]:
        with pytest.raises(ValueError):
            held_perpetuals(universe, {key: size})
    for rows in [[], [("A", 0, False)] * 2, [("A", True, False)], [("", 1, False)]]:
        with pytest.raises(ValueError):
            perpetual_universe(rows)


def test_ensure_creates_only_missing_and_checks_full_readback():
    rows = {"one": uuid4()}
    writes = []

    def create(keys):
        writes.append(keys)
        new = {key: uuid4() for key in keys}
        rows.update(new)
        return new

    for keys in ([], ["one", "two", "two"], ["one", "two"]):
        result = ensure_catalog_rows(keys, read_verified=lambda _: rows, create_missing=create)
        assert result == {key: rows[key] for key in keys}
    assert writes == [["two"]]


def test_concurrent_or_lost_write_requires_complete_verified_result():
    rows = {}

    def lost(keys):
        rows["one"] = uuid4()
        raise TimeoutError

    with pytest.raises(TimeoutError):
        ensure_catalog_rows(["one", "two"], read_verified=lambda _: rows, create_missing=lost)
    rows.clear()
    assert ensure_catalog_rows(["one"], read_verified=lambda _: rows, create_missing=lost) == rows
    with pytest.raises(ValueError):
        ensure_catalog_rows(
            ["one", "two"], read_verified=lambda _: rows, create_missing=lambda _: {"two": uuid4()}
        )
    with pytest.raises(ValueError):
        ensure_catalog_rows(
            ["one", "two"],
            read_verified=lambda _: {"one": rows["one"], "two": rows["one"]},
            create_missing=lost,
        )
