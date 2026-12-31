"""Stable identities for independently owned watches of a public EVM address."""

import json
import re
from uuid import NAMESPACE_URL, uuid5

from ms_markets_connectors.services.ownership import AccountOwner


def scoped_address_key(owner: AccountOwner, *, market: str, network: str, address: str) -> str:
    """Return a storage suffix. Authorize from the binding, never from this public ID."""
    if not owner.user_uid or not owner.gateway_uid or not market.strip():
        raise ValueError("Missing address scope")
    if network not in ("mainnet", "testnet") or not re.fullmatch("0x[0-9a-fA-F]{40}", address):
        raise ValueError("Invalid address or network")
    address = address.lower()
    scope = json.dumps(
        [market, network, owner.gateway_uid, owner.user_uid, address], separators=(",", ":")
    )
    return f"{network}:{uuid5(NAMESPACE_URL, scope).hex}:{address}"
