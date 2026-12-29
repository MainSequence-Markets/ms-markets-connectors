from __future__ import annotations

import copy
import datetime as dt
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel

ToolHandler = Callable[[Mapping[str, Any]], Any]
ExecutionMode = Literal["parallel", "sequential"]


@dataclass(frozen=True, slots=True)
class ProjectAgentTool:
    """One Tau-visible tool backed by a synchronous project service."""

    name: str
    label: str
    description: str
    parameters: dict[str, Any]
    execution_mode: ExecutionMode
    handler: ToolHandler


def _inline_model_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Return a self-contained JSON schema suitable for nesting in a tool case."""

    schema = model.model_json_schema()
    definitions = schema.pop("$defs", {})

    def resolve(value: Any) -> Any:
        if isinstance(value, list):
            return [resolve(item) for item in value]
        if not isinstance(value, dict):
            return value
        reference = value.get("$ref")
        if isinstance(reference, str) and reference.startswith("#/$defs/"):
            key = reference.removeprefix("#/$defs/")
            if key not in definitions:
                raise ValueError(f"Unresolved Pydantic schema reference: {reference}")
            replacement = resolve(copy.deepcopy(definitions[key]))
            siblings = {key: item for key, item in value.items() if key != "$ref"}
            if siblings:
                replacement = {**replacement, **resolve(siblings)}
            return replacement
        return {key: resolve(item) for key, item in value.items()}

    return resolve(schema)


def _operation_case(
    operation: str,
    *,
    properties: Mapping[str, Mapping[str, Any]] | None = None,
    required: tuple[str, ...] = (),
) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "operation": {"type": "string", "const": operation},
            **dict(properties or {}),
        },
        "required": ["operation", *required],
        "additionalProperties": False,
    }


def _operations(*cases: dict[str, Any]) -> dict[str, Any]:
    # MCP requires an object input schema at the root, even for discriminated operations.
    return {"type": "object", "oneOf": list(cases)}


def _string(description: str) -> dict[str, Any]:
    return {"type": "string", "minLength": 1, "description": description}


def _uid(label: str) -> dict[str, Any]:
    return _string(f"Public UID of the {label} in the current Organization Environment.")


def _confirmation() -> dict[str, Any]:
    return _string("Exact destructive confirmation text: DELETE <uid>.")


def _page_properties(*, maximum: int = 100) -> dict[str, dict[str, Any]]:
    return {
        "limit": {"type": "integer", "minimum": 1, "maximum": maximum, "default": 25},
        "offset": {"type": "integer", "minimum": 0, "default": 0},
    }


def _request(model: type[BaseModel], description: str) -> dict[str, Any]:
    schema = _inline_model_schema(model)
    schema["description"] = description
    return schema


def _operation(arguments: Mapping[str, Any], allowed: set[str]) -> str:
    operation = str(arguments.get("operation") or "").strip()
    if operation not in allowed:
        choices = ", ".join(sorted(allowed))
        raise ValueError(f"operation must be one of: {choices}.")
    return operation


def _required_text(arguments: Mapping[str, Any], key: str) -> str:
    value = arguments.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} must be a non-empty string.")
    return value.strip()


def _optional_text(arguments: Mapping[str, Any], key: str) -> str | None:
    value = arguments.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} must be a non-empty string when supplied.")
    return value.strip()


def _integer(
    arguments: Mapping[str, Any],
    key: str,
    *,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    value = arguments.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{key} must be an integer between {minimum} and {maximum}.")
    return value


def _uids(arguments: Mapping[str, Any]) -> list[str] | None:
    """The ``uids`` a list filters on: one call for several UIDs, not a get per UID (#46)."""
    values = arguments.get("uids")
    if values is None:
        return None
    try:
        return [str(uuid.UUID(value)) for value in values]
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("uids must be a list of UIDs.") from exc


def _page(arguments: Mapping[str, Any], *, maximum: int = 100) -> tuple[int, int]:
    limit = _integer(arguments, "limit", default=25, minimum=1, maximum=maximum)
    offset = _integer(arguments, "offset", default=0, minimum=0, maximum=2_147_483_647)
    if offset % limit:
        raise ValueError("offset must be an exact multiple of limit.")
    return limit, offset


def _request_model(arguments: Mapping[str, Any], model: type[BaseModel]) -> BaseModel:
    raw = arguments.get("request")
    if not isinstance(raw, Mapping):
        raise ValueError("request must be an object.")  # noqa: TRY004 - API callers map invalid values to a validation error
    return model.model_validate(dict(raw))


def _datetime(value: Any, *, key: str) -> dt.datetime | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value
    if not isinstance(value, str):
        raise ValueError(f"{key} must be an ISO-8601 datetime string.")  # noqa: TRY004 - API callers map invalid values to a validation error
    try:
        return dt.datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{key} must be an ISO-8601 datetime string.") from exc


def _require_found(value: Any, *, label: str, uid: str) -> Any:
    if value is None:
        raise LookupError(f"{label} {uid} does not exist.")
    return value


def _confirm_delete(arguments: Mapping[str, Any], uid: str) -> None:
    expected = f"DELETE {uid}"
    if arguments.get("confirmation") != expected:
        raise ValueError(f"confirmation must exactly equal {expected!r}.")
