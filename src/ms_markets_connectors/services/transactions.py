"""API composites bound to the provider's authorized Markets client at call time."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .markets import MARKETS_BATCH_SIZE, batches

if TYPE_CHECKING:
    from msm.client import MarketsClient


@dataclass(frozen=True, slots=True)
class Retirements:
    """What retiring several portfolios did, by canonical portfolio uid."""

    # Retired by this call or already retired: the ``Portfolio`` as Markets answered it.
    retired: dict[str, Any]
    # Markets has no such portfolio.
    missing: set[str]
    # Not retired, with Markets' reason: an account's current target names it, or it changed
    # while it was being retired.
    refused: dict[str, str]


@dataclass(frozen=True, slots=True)
class PortfolioDeletes:
    """What deleting several portfolios did, by canonical portfolio uid."""

    deleted: list[str]
    # Not deleted, with Markets' reason: missing, referenced, or not the caller's to delete.
    failed: dict[str, str]


def _explicit_selection(uid: Any) -> dict[str, Any]:
    return _explicit_selections([uid])


def _explicit_selections(uids: Sequence[Any]) -> dict[str, Any]:
    return {"selection": {"mode": "explicit", "uids": [str(uid) for uid in uids]}, "options": {}}


def delete_account(account_uid: Any) -> dict[str, Any] | None:
    """Delete the account with its whole history in one transaction (``Account.delete``).

    Another application's ``CASCADE`` keys go with it and its ``RESTRICT`` keys refuse it
    (``MarketsConflictError``). ``None`` when the account does not exist.
    """
    from msm.api.accounts import Account

    return Account.delete(account_uid)


@dataclass(frozen=True)
class MarketsTransactions:
    client: Callable[[], MarketsClient]

    def register_account(self, request: Mapping[str, Any]) -> Any:
        """One ``registerAccount`` call (ms-markets ADR 0051): account, assets and holdings at once.

        Markets creates the missing asset types, assets and cash currency asset, writes the asset
        snapshots that changed, creates the account or updates its differing fields, and writes the
        holdings, in one transaction; it writes nothing when nothing changed. The call goes through the
        process's Markets API backend, so it waits for a starting Markets API only as long as the
        caller will (ADR 0020). Returns ms-markets' ``AccountRegistrationResponse``.
        """
        return self.client().register_account(request)

    def account_target_positions(self, account_uid: Any) -> Any:
        """The account's latest target (``getAccountTargetPositions``): its exposure rows.

        A portfolio row states a share of NAV or an amount and carries the portfolio's
        ``unique_identifier``; an account with no target, or a cleared one, answers no position.
        """
        return self.client().account_target_positions(account_uid)

    def allocate_account_virtual_funds(
        self,
        account_uid: Any,
        *,
        position_set_uid: Any,
        valuation_time: Any,
        sized_targets: Sequence[Mapping[str, Any]],
    ) -> Any:
        """Plan and write the allocation of the holdings snapshot at ``valuation_time`` in one call
        (``allocateAccountVirtualFunds``).

        ``sized_targets`` gives every exposure of the ``PositionSet`` in units. No price is sent. The
        default policy runs; Markets plans from these inputs and writes in one transaction.
        """
        return self.client().allocate_account_virtual_funds(
            account_uid,
            position_set_uid=position_set_uid,
            valuation_time=valuation_time,
            sized_targets=list(sized_targets),
        )

    def retire_portfolios(self, portfolio_uids: Iterable[Any]) -> Retirements:
        """Retire portfolios from now on: one ``bulkRetirePortfolios`` per batch (ms-markets ADR
        0049, MainSequenceMarkets#124).

        Nothing is deleted; retiring a retired portfolio returns it unchanged. Markets retires every
        selected portfolio no account's current target names, in one update, and lists each other
        one in ``failed`` with the reason, which never stops the others.
        """
        client = self.client()
        retired: dict[str, Any] = {}
        missing: set[str] = set()
        refused: dict[str, str] = {}
        for batch in batches(str(uuid.UUID(str(uid))) for uid in portfolio_uids):
            answer = client.bulk_retire_portfolios(batch)
            for portfolio in answer.retired:
                retired[str(uuid.UUID(str(portfolio.uid)))] = portfolio
            for failure in answer.failed:
                uid = str(uuid.UUID(str(failure.uid)))
                if failure.detail == f"Portfolio {uid} was not found.":
                    missing.add(uid)
                else:
                    refused[uid] = failure.detail
        return Retirements(retired=retired, missing=missing, refused=refused)

    def current_target_account_uids(self, portfolio_uid: Any) -> list[str]:
        """Accounts whose current target names the portfolio (``listPortfolioAccountTargets``).

        Only current targets: an account that named it earlier, or cleared its target, is not
        listed. Read in pages of ``MARKETS_BATCH_SIZE``.
        """
        client = self.client()
        accounts: list[str] = []
        offset = 0
        while True:
            page = client.portfolio_account_targets(
                portfolio_uid, limit=MARKETS_BATCH_SIZE, offset=offset
            )
            accounts.extend(str(uuid.UUID(str(item.account_uid))) for item in page.items)
            if not page.page_info.has_next_page:
                return accounts
            offset += MARKETS_BATCH_SIZE

    def clear_account_target(self, account_uid: Any, *, at: Any) -> Any:
        """Clear the account's current target at ``at``: an empty snapshot (ms-markets ADR 0049)."""
        return self.client().clear_account_target_positions(account_uid, target_positions_date=at)

    def account_delete_preflight(self, account_uid: Any) -> dict[str, Any]:
        """What would refuse deleting the account, from ms-markets' preflight (its ADR 0050).

        ``other_namespace_restricts`` are only warnings there: Markets cannot count another
        application's rows, so the delete can still be refused by them.
        """
        from msm.client.client import API_PREFIX

        return self.client().request(
            "POST",
            f"{API_PREFIX}/account/bulk-delete/preflight/",
            json=_explicit_selection(account_uid),
        )

    def portfolio_delete_blockers(self, portfolio_uid: Any) -> list[str]:
        """Why the portfolio cannot be deleted: target rows or virtual funds of any account's history.

        From ms-markets' portfolio delete preflight, which changes nothing.
        """
        return self.portfolios_delete_blockers([portfolio_uid])[str(uuid.UUID(str(portfolio_uid)))]

    def portfolios_delete_blockers(self, portfolio_uids: Iterable[Any]) -> dict[str, list[str]]:
        """``portfolio_delete_blockers`` of several portfolios: one preflight per batch (issue #46).

        ms-markets' preflight (``preflightBulkDeletePortfolios``, ms-markets 4.2.0) takes the
        explicit selection and answers ``portfolios``, each with its ``uid`` and its own
        ``blockers``, and ``blockers`` for the whole request: each portfolio's, prefixed with
        ``Portfolio '<unique_identifier>'``, ``Portfolio <uid> was not found.`` for a missing one,
        and those of the delete's own table impact. Each portfolio gets its own blockers and its
        not-found; any other blocker of the request blocks every portfolio of it.
        """
        from msm.client.client import API_PREFIX

        # ms-markets names each portfolio by its canonical uid.
        uids = list(dict.fromkeys(str(uuid.UUID(str(uid))) for uid in portfolio_uids))
        blockers: dict[str, list[str]] = {uid: [] for uid in uids}
        for batch in batches(uids):
            preflight = (
                self.client().request(
                    "POST",
                    f"{API_PREFIX}/portfolio/bulk-delete/preflight/",
                    json=_explicit_selections(batch),
                )
                or {}
            )
            labels = []
            for item in preflight.get("portfolios") or []:
                uid = str(uuid.UUID(str(item["uid"])))
                labels.append(f"Portfolio {item.get('unique_identifier')!r}: ")
                if uid in blockers:
                    blockers[uid].extend(str(blocker) for blocker in item.get("blockers") or [])
            for blocker in preflight.get("blockers") or []:
                text = str(blocker)
                if any(text.startswith(label) for label in labels):
                    continue
                missing = [uid for uid in batch if text == f"Portfolio {uid} was not found."]
                for uid in missing or batch:
                    blockers[uid].append(text)
        return blockers

    def delete_portfolios(self, portfolio_uids: Iterable[Any]) -> PortfolioDeletes:
        """Delete several portfolios nothing references: one ``bulkDeletePortfolios`` per batch.

        The set-based form of ``delete_portfolio`` (issue #46). Since ms-markets 5.3.0
        (MainSequenceMarkets#127) it deletes every portfolio that may go in one transaction, its own
        weights and values with each, and lists each other one in ``failed`` with the reason instead
        of refusing the request.
        """
        deleted: list[str] = []
        failed: dict[str, str] = {}
        uids = dict.fromkeys(str(uuid.UUID(str(uid))) for uid in portfolio_uids)
        for batch in batches(uids):
            answer = self.client().bulk_delete_portfolios(batch)
            deleted.extend(str(item.uid) for item in answer.deleted)
            for item in answer.failed:
                failed[str(item.uid)] = item.detail
        return PortfolioDeletes(deleted=deleted, failed=failed)

    def delete_portfolio(self, portfolio_uid: Any) -> dict[str, Any]:
        """Delete a portfolio nothing references (``DELETE /portfolio/{uid}/``, ms-markets ADR 0049).

        Its datasets in Markets, its weights and values among them (ADR 0031), go with it in one
        transaction. ``Portfolio.delete`` deletes nothing since ms-markets 4.2.0, so the route is
        called. This application's private rows that reference it (rebalance state) refuse the
        delete with ``RESTRICT``, so ``delete_private_series`` deletes them first. Markets refuses a
        referenced or missing portfolio (``MarketsConflictError``, ``LookupError``).
        """
        return self.client().delete_portfolio(uuid.UUID(str(portfolio_uid))).model_dump(mode="json")
