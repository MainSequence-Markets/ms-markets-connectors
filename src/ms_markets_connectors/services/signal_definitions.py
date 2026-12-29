"""Account-scoped signal keys, application weights, definition CRUD and retirement."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from msm.base import new_markets_uid

SIGNAL_KEY_SEPARATOR = "/"

_UNSET_DESCRIPTION = object()


class SignalDefinitionError(Exception):
    """A refusal with a stable code; the message never quotes a key or a name."""

    def __init__(self, code: str, message: str, *, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def account_signal_key(account_uid: Any, key: str) -> str:
    """The ms-markets key of a new definition's signal: the account's UID with its key."""
    return f"{uuid.UUID(str(account_uid))}{SIGNAL_KEY_SEPARATOR}{key}"


def legacy_signal_key(configuration_uid: Any) -> str:
    """The key of the signal a portfolio created before ADR 0028 publishes to: its own UID."""
    return str(uuid.UUID(str(configuration_uid)))


def definition_signal_uid(
    definition: Any, *, provider_signal_uid_for_key: Callable[..., Any]
) -> str:
    return provider_signal_uid_for_key(definition.signal_key)


def normalize_key(value: Any) -> str:
    key = str(value or "")
    if not key.strip():
        raise SignalDefinitionError("invalid_signal_key", "The signal key must not be empty.")
    if key != key.strip():
        raise SignalDefinitionError(
            "invalid_signal_key", "The signal key must not start or end with spaces."
        )
    if len(key) > 255:
        raise SignalDefinitionError(
            "invalid_signal_key", "The signal key must be at most 255 characters."
        )
    return key


def _name(value: Any) -> str:
    name = str(value or "").strip()
    if not name:
        raise SignalDefinitionError("invalid_signal_name", "The signal name must not be empty.")
    if len(name) > 255:
        raise SignalDefinitionError(
            "invalid_signal_name", "The signal name must be at most 255 characters."
        )
    return name


def _description(value: Any) -> str | None:
    normalized = str(value).strip() if value is not None else ""
    return normalized or None


def account_signal_definition(
    account_uid: Any,
    key: str,
    *,
    SignalDefinitionType: type[Any],
    start_runtime: Callable[..., Any],
) -> Any | None:
    start_runtime()
    rows = SignalDefinitionType.filter(
        account_uid=uuid.UUID(str(account_uid)), key=normalize_key(key), limit=1
    )
    return rows[0] if rows else None


def _require_signal_free(
    signal_key: str,
    *,
    read_signal_observation_bounds: Callable[..., Any],
    provider_signal_uid_for_key: Callable[..., Any],
) -> None:
    """Refuse a key whose signal still holds observations: a kept signal is never reused."""
    bounds = read_signal_observation_bounds(signal_uid=provider_signal_uid_for_key(signal_key))
    if bounds.last_observation_at is not None:
        raise SignalDefinitionError(
            "signal_key_taken",
            "A retired portfolio still follows the signal of this key; give another key.",
            status_code=409,
        )


def create_signal_definition(
    *,
    account_uid: Any,
    key: Any,
    name: Any,
    description: Any = None,
    signal_key: str | None = None,
    key_checked: bool = False,
    SignalDefinitionType: type[Any],
    SignalDefinitionTableType: type[Any],
    start_runtime: Callable[..., Any],
    provider_utc_now: Callable[..., Any],
    require_signal_free: Callable[..., Any],
    provider_account_signal_definition: Callable[..., Any],
) -> Any:
    """Store a definition of the account; the caller has checked the account's owner.

    ``signal_key`` is given only for a portfolio created before ADR 0028, whose signal keeps its
    configuration UID as its key (decision 9). ``key_checked`` is a portfolio create's, which has
    just read that the account has no definition with this key, or made the key from a new UID:
    the key is not read again, and the account's unique key refuses a concurrent one (#46).
    """
    from msm.api.base import operation_result_rows
    from msm.bootstrap import resolve_runtime
    from msm.repositories.crud import create_model

    account = uuid.UUID(str(account_uid))
    normalized_key = normalize_key(key)
    values = {
        "uid": new_markets_uid(),
        "account_uid": account,
        "key": normalized_key,
        "signal_key": signal_key or account_signal_key(account, normalized_key),
        "name": _name(name),
        "description": _description(description),
    }
    start_runtime()
    if not key_checked and provider_account_signal_definition(account, normalized_key) is not None:
        raise SignalDefinitionError(
            "signal_key_exists",
            "This account already has a signal with this key.",
            status_code=409,
        )
    if signal_key is None:
        require_signal_free(values["signal_key"])
    now = provider_utc_now()
    runtime = resolve_runtime(models=[SignalDefinitionTableType], row_model_name="SignalDefinition")
    result = create_model(
        runtime.context,
        model=SignalDefinitionTableType,
        values={**values, "created_at": now, "updated_at": now},
    )
    rows = operation_result_rows(result)
    if not rows:
        raise RuntimeError("Signal definition create returned no row.")
    return SignalDefinitionType.model_validate(rows[0])


def update_signal_definition(
    definition_uid: Any,
    *,
    name: Any = None,
    description: Any = _UNSET_DESCRIPTION,
    SignalDefinitionType: type[Any],
    provider_get_signal_definition: Callable[..., Any],
    provider_utc_now: Callable[..., Any],
) -> Any:
    """Change the name or the description; the key and the account never change."""
    if provider_get_signal_definition(definition_uid) is None:
        raise LookupError(f"Signal definition {definition_uid!s} does not exist.")
    values: dict[str, Any] = {}
    if name is not None:
        values["name"] = _name(name)
    if description is not _UNSET_DESCRIPTION:
        values["description"] = _description(description)
    if not values:
        raise ValueError("At least one signal definition field must be provided.")
    return SignalDefinitionType.update(definition_uid, {**values, "updated_at": provider_utc_now()})


def signal_kept_by_ended_portfolio(
    signal_uid: str, *, ended_signal_uids: Callable[..., Any]
) -> bool:
    """Whether a retired ``Portfolio`` of a deleted portfolio still follows the signal."""
    return str(signal_uid) in ended_signal_uids([signal_uid])


def delete_signal_rows(signal_uid: str, *, provider_delete_signals_rows: Callable[..., Any]) -> str:
    """Delete a signal's rows unless a retired ``Portfolio`` still follows it.

    The signal-asset rows here, then its weights and ``SignalMetadata`` in Markets with
    ``end_signal``, which Markets refuses while a ``Portfolio`` follows the signal (ADR 0028,
    decision 5; ADR 0031, decision 7). Answers ``"deleted"`` or ``"kept"``.
    """
    return provider_delete_signals_rows([signal_uid])[str(signal_uid)]


def delete_signals_rows(
    signal_uids: Any,
    *,
    kept: Any = (),
    end_signals: Callable[..., Any],
    ended_signal_uids: Callable[..., Any],
    forget_signals_assets: Callable[..., Any],
) -> dict[str, str]:
    """``delete_signal_rows`` for several signals, set-based.

    One read of which signals a retired ``Portfolio`` keeps; for the others one delete of their
    signal-asset rows, one Markets read of their ``SignalMetadata``, then ``end_signal`` for each
    registered one, together. ``kept`` names signals the caller knows a retired ``Portfolio``
    follows, such as the ones it just recorded: they are not read again, and when every signal
    is among them nothing is read at all. Answers each signal's ``"deleted"`` or ``"kept"``.
    """
    values = list(dict.fromkeys(str(uid) for uid in signal_uids))
    if not values:
        return {}
    known = {str(uid) for uid in kept}
    unknown = [uid for uid in values if uid not in known]
    kept = known | (ended_signal_uids(unknown) if unknown else set())
    free = [uid for uid in values if uid not in kept]
    if free:
        forget_signals_assets(free)
        end_signals(free)
    return {uid: "kept" if uid in kept else "deleted" for uid in values}


def end_signal_definitions(
    definitions: Any,
    *,
    delete_rows_in: Callable[..., Any],
    portfolio_counts_by_definition: Callable[..., Any],
    SignalDefinitionTableType: type[Any],
    provider_definition_signal_uid: Callable[..., Any],
    provider_delete_signals_rows: Callable[..., Any],
) -> dict[str, dict[str, Any]]:
    """Delete, set-based, the definitions no portfolio follows any more (issue #38, #46).

    One grouped read of their followers, one delete of the free ones, then their signals' rows
    as ``delete_signals_rows`` decides. Answers each definition's ``{"state", "signal"}``:
    ``followed`` (kept), or ``deleted`` with its signal's ``{"uid", "state"}``.
    """
    by_uid = {str(definition.uid): definition for definition in definitions}
    if not by_uid:
        return {}
    followed = portfolio_counts_by_definition(list(by_uid))
    free = [definition for uid, definition in by_uid.items() if not followed.get(uid)]
    delete_rows_in(SignalDefinitionTableType, "uid", [definition.uid for definition in free])
    signals = provider_delete_signals_rows(
        [provider_definition_signal_uid(definition) for definition in free]
    )
    answers: dict[str, dict[str, Any]] = {
        uid: {"state": "followed", "signal": None} for uid in by_uid if followed.get(uid)
    }
    for definition in free:
        signal_uid = provider_definition_signal_uid(definition)
        answers[str(definition.uid)] = {
            "state": "deleted",
            "signal": {"uid": signal_uid, "state": signals[signal_uid]},
        }
    return answers


def delete_signal_definition(
    definition_uid: Any,
    *,
    PortfolioConfiguration: type[Any],
    SignalDefinitionType: type[Any],
    provider_get_signal_definition: Callable[..., Any],
    provider_definition_signal_uid: Callable[..., Any],
    provider_delete_signal_rows: Callable[..., Any],
) -> dict[str, Any]:
    """Delete a definition no portfolio follows, and its signal's rows when nothing keeps them.

    The caller has checked the account's owner.
    """
    definition = provider_get_signal_definition(definition_uid)
    if definition is None:
        raise LookupError(f"Signal definition {definition_uid!s} does not exist.")
    if PortfolioConfiguration.filter(signal_definition_uid=definition.uid, limit=1):
        raise SignalDefinitionError(
            "signal_followed",
            "Portfolios follow this signal; delete them first.",
            status_code=409,
        )
    signal_uid = provider_definition_signal_uid(definition)
    SignalDefinitionType.delete(definition.uid)
    return {
        "uid": str(definition.uid),
        "deleted": True,
        "signal": {"uid": signal_uid, "state": provider_delete_signal_rows(signal_uid)},
    }
