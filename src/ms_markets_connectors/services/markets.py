"""Bounded access to the configured Markets remote row backend."""

from __future__ import annotations

import contextvars
import uuid
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any

# Largest key list or page one Markets row call carries (the Markets by-uids routes cap at 500).
MARKETS_BATCH_SIZE = 500
# Most one-item Markets calls ``each_together`` has in flight at once.
MARKETS_CONCURRENT_CALLS = 8


def all_together(*calls: Callable[[], Any]) -> list[Any]:
    """Run calls that do not depend on each other together: independent reads of MetaTables
    and of Markets that would otherwise wait for each other.

    At most ``MARKETS_CONCURRENT_CALLS`` are in flight at once. Each runs in a copy of the
    caller's context, so it acts as the caller's own calls do. Answers in the order of
    ``calls``; every call runs, and the first failure in that order is raised once all have
    ended.
    """
    if len(calls) < 2:
        return [call() for call in calls]
    with ThreadPoolExecutor(max_workers=min(MARKETS_CONCURRENT_CALLS, len(calls))) as pool:
        futures = [pool.submit(contextvars.copy_context().run, call) for call in calls]
    return [future.result() for future in futures]


def each_together[T, R](call: Callable[[T], R], values: Iterable[T]) -> list[R]:
    """``call`` once per value, together, for a Markets route that takes one item at a time.

    As ``all_together``: at most ``MARKETS_CONCURRENT_CALLS`` in flight, each in a copy of the
    caller's context, answers in the order of ``values``, and the first failure raised once
    every call has ended.
    """
    items = list(values)
    return all_together(*(lambda item=item: call(item) for item in items))


def batches[T](values: Iterable[T], size: int = MARKETS_BATCH_SIZE) -> list[list[T]]:
    """Split ``values`` (deduplicated, order kept) into lists of at most ``size`` items."""
    if size <= 0:
        raise ValueError("Batch size must be positive.")
    unique = list(dict.fromkeys(values))
    return [unique[start : start + size] for start in range(0, len(unique), size)]


def read_in_batches[T](read: Callable[[list[T]], Sequence[Any]], values: Iterable[T]) -> list[Any]:
    """Call ``read`` once per batch of keys and concatenate the rows."""
    return [row for batch in batches(values) for row in read(batch)]


def write_in_batches[T](write: Callable[[list[T]], Any], values: Iterable[T]) -> None:
    """Call ``write`` once per batch of keys: one statement or request per batch, never per key."""
    for batch in batches(values):
        write(batch)


def read_all_pages(read_page: Callable[[int, int], Sequence[Any]], total: int) -> list[Any]:
    """Read ``total`` rows in pages of ``MARKETS_BATCH_SIZE`` (``read_page(limit, offset)``)."""
    offsets = range(0, max(int(total), 0), MARKETS_BATCH_SIZE)
    return [row for offset in offsets for row in read_page(MARKETS_BATCH_SIZE, offset)]


def assets_by_uid(asset_uids: Iterable[Any]) -> dict[str, Any]:
    """Markets ``Asset`` rows keyed by uid string, read in batches."""
    from msm.api.assets import Asset

    uids = [str(uuid.UUID(str(value))) for value in asset_uids if value not in (None, "")]
    rows = read_in_batches(lambda batch: Asset.filter(uid__in=batch, limit=len(batch)), uids)
    return {str(row.uid): row for row in rows}


def assets_by_identifier(unique_identifiers: Iterable[str]) -> dict[str, Any]:
    """Markets ``Asset`` rows keyed by ``unique_identifier``, read in batches."""
    from msm.api.assets import Asset

    identifiers = [str(value) for value in unique_identifiers if str(value or "").strip()]
    rows = read_in_batches(
        lambda batch: Asset.get_many_by_unique_identifier(batch).values(), identifiers
    )
    return {str(row.unique_identifier): row for row in rows}


def openfigi_details_by_asset_uid(asset_uids: Iterable[Any]) -> dict[str, Any]:
    """Markets ``OpenFigiDetails`` rows keyed by asset uid string, read in batches."""
    from msm.api.assets import OpenFigiDetails

    uids = [str(value) for value in asset_uids if value not in (None, "")]
    rows = read_in_batches(
        lambda batch: OpenFigiDetails.filter(asset_uid__in=batch, limit=len(batch)), uids
    )
    return {str(row.asset_uid): row for row in rows}


def category_member_asset_uids(category_uid: Any) -> list[str]:
    """Asset uids of one ``AssetCategory``'s memberships, in asset uid order."""
    from msm.api.assets import AssetCategoryMembership

    total = AssetCategoryMembership.count(category_uid=str(category_uid))
    rows = read_all_pages(
        lambda limit, offset: AssetCategoryMembership.filter(
            category_uid=str(category_uid), order_by="asset_uid", limit=limit, offset=offset
        ),
        total,
    )
    return [str(row.asset_uid) for row in rows]


def account_order_uids(account_identifier: str) -> list[uuid.UUID]:
    """The uids of the account's Markets ``Order`` rows (ms-markets ADR 0064), read in pages.

    The account's order states and events in this application's instances name their order by
    this uid only.
    """
    from msm.api import Order

    uids: list[uuid.UUID] = []
    while True:
        page = Order.filter(
            account_identifier=str(account_identifier),
            order_by="uid",
            limit=MARKETS_BATCH_SIZE,
            offset=len(uids),
        )
        uids.extend(row.uid for row in page)
        if len(page) < MARKETS_BATCH_SIZE:
            return uids
