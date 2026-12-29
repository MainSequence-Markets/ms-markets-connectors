from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

OWNER_GATEWAY_COLUMN = "owner_gateway_uid"
OWNER_USER_COLUMN = "owner_user_uid"


@dataclass(frozen=True)
class AccountOwner:
    gateway_uid: str
    user_uid: str

    @classmethod
    def main_sequence_user(cls, uid: str) -> AccountOwner:
        return cls(gateway_uid=uid, user_uid=uid)

    @property
    def is_external(self) -> bool:
        """True for a person vouched for by a gateway application, not a Main Sequence user."""
        return self.gateway_uid != self.user_uid

    def column_values(self) -> dict[str, str]:
        return {OWNER_GATEWAY_COLUMN: self.gateway_uid, OWNER_USER_COLUMN: self.user_uid}


def registered_owner(registration: Mapping[str, Any] | None) -> AccountOwner | None:
    """The owner recorded on a registration row, or None when it has none."""
    if not registration:
        return None
    gateway_uid = registration.get(OWNER_GATEWAY_COLUMN)
    user_uid = registration.get(OWNER_USER_COLUMN)
    if not gateway_uid or not user_uid:
        return None
    return AccountOwner(gateway_uid=str(gateway_uid), user_uid=str(user_uid))


def is_claim_by_external_person(
    registration: Mapping[str, Any] | None,
    owner: AccountOwner | None,
) -> bool:
    """Whether a registration would make an external person the owner of an unowned account."""
    return owner is not None and owner.is_external and registered_owner(registration) is None


@dataclass(frozen=True)
class OwnerPolicy:
    owned_by_another: type[Exception]
    without_owner: type[Exception]

    def require_owner_may_register(
        self,
        registration: Mapping[str, Any] | None,
        owner: AccountOwner,
    ) -> None:
        """Refuse a registration that would take an account away from its recorded owner.

        No row and a row without an owner are both claimed by ``owner``; the same owner registers
        again as before.
        """
        current = registered_owner(registration)
        if current is not None and current != owner:
            raise self.owned_by_another()

    def require_owner_may_configure(
        self,
        registration: Mapping[str, Any] | None,
        owner: AccountOwner,
    ) -> None:
        """Refuse a configuration that would run with another owner's keys (ADR 0022).

        An account without an owner stays open to every principal, as before; a missing one is left
        for the configuration service to report.
        """
        self.require_owner_may_register(registration, owner)

    def require_account_owner(
        self,
        registration: Mapping[str, Any] | None,
        owner: AccountOwner,
    ) -> None:
        """Only the account's owner creates or changes its portfolios, signals and feeds (ADR 0028).

        An account without an owner takes one at its next key registration (ADR 0019 section 8);
        until then nobody creates anything on it. A missing registration is left for the caller.
        """
        if not registration:
            return
        recorded = registered_owner(registration)
        if recorded is None:
            raise self.without_owner()
        if recorded != owner:
            raise self.owned_by_another()
