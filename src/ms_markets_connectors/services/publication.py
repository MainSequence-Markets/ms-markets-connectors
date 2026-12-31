"""Publish nonempty, immutable snapshots for an already authorized Markets account."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from .holdings import read_snapshot
from .sync_context import counted
from .transactions import MarketsTransactions


@dataclass(frozen=True)
class HoldingsPublisher:
    transactions: MarketsTransactions

    def publish(
        self,
        *,
        account: Any,
        at: datetime,
        positions: list,
        asset_uids: dict[str, UUID],
        fresh: bool = False,
    ) -> UUID:
        """Only skip the initial lookup for a newly claimed capture.

        Markets compares existing positions and atomically refuses a different set
        at the same time with overwrite=False. Always reconcile lost responses
        by exact set and rows. Never retry a write here.
        """
        from msm.api.accounts import AccountHoldingsSnapshots, AccountRegistrationRequest

        expected = {
            p.asset_identifier: (
                asset_uids[p.asset_identifier],
                p.quantity,
                p.direction,
                p.extra_details,
            )
            for p in positions
        }
        if (
            not expected
            or len(expected) != len(positions)
            or expected.keys() != asset_uids.keys()
            or at.utcoffset() is None
            or len(set(asset_uids.values())) != len(asset_uids)
        ):
            raise ValueError("Invalid snapshot identities")
        request = AccountRegistrationRequest(
            account={
                "unique_identifier": account.unique_identifier,
                "account_name": account.account_name,
                "is_paper": account.is_paper,
            },
            holdings_date=at,
            positions=positions,
            overwrite=False,
        )

        def verify(rows, header):
            observed = {}
            for row in rows:
                if (
                    datetime.fromisoformat(str(row["time_index"])) != at
                    or str(row.get("account_uid", account.uid)) != str(account.uid)
                    or str(row.get("holdings_set_uid", header)) != str(header)
                ):
                    raise ValueError("Conflicting Markets header")
                observed[row["asset_identifier"]] = (
                    UUID(str(row["asset"]["uid"])),
                    Decimal(str(row["quantity"])),
                    row["direction"],
                    row.get("extra_details") or {},
                )
            if len(rows) != len(expected) or observed != expected:
                raise ValueError("Conflicting Markets holdings")
            return header

        def reconcile():
            saved = read_snapshot(account.uid, at)
            if saved is not None:
                return verify(saved.holdings, saved.holdings_set_uid)
            return None

        if not fresh and (existing := reconcile()):
            return existing
        try:
            receipt = counted(
                "markets",
                self.transactions.register_account,
                request.model_dump(mode="json", exclude_none=True),
            )
        except PermissionError:
            raise
        except Exception:
            if existing := reconcile():
                return existing
            raise
        if (
            receipt.account.uid != account.uid
            or receipt.account.unique_identifier != account.unique_identifier
            or receipt.account.is_paper != account.is_paper
            or receipt.holdings_date != at
            or receipt.asset_uids != asset_uids
            or receipt.holdings_set_uid is None
        ):
            raise ValueError("Invalid registration receipt")
        # A nonempty, exact-time read carries its own set UID. Flat snapshots
        # and uncertain outcomes require the independent header lookup above.
        saved = counted(
            "markets",
            AccountHoldingsSnapshots.get,
            account_uid=account.uid,
            holdings_date=at,
            include_asset_detail=True,
        )
        if (
            not saved
            or str(saved.get("holdings_set_uid")) != str(receipt.holdings_set_uid)
            or datetime.fromisoformat(str(saved["holdings_date"])) != at
        ):
            raise ValueError("Conflicting Markets receipt")
        return verify(saved["holdings"], receipt.holdings_set_uid)
