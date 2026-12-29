"""Validate complete timestamped observations before a publication."""

from __future__ import annotations

import datetime as dt
import math
import numbers
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

UTC = dt.UTC


class ProvidedWeightsError(Exception):
    """A refusal with a stable code; the message never quotes submitted values."""

    def __init__(self, code: str, message: str, *, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class PortfolioOwnedByAnotherError(ProvidedWeightsError):
    def __init__(self) -> None:
        # Never names the owner (ADR 0019).
        super().__init__(
            "portfolio_owned_by_another",
            "This portfolio belongs to another owner.",
            status_code=403,
        )


@dataclass(frozen=True, slots=True)
class PublishedWeights:
    signal_uid: str
    observation_count: int
    asset_count: int
    first_observed_at: dt.datetime
    last_observed_at: dt.datetime
    # When these weights take effect for the portfolio they were given to: the rebalance after
    # the last of them (issue #48). Set by ``give_portfolio_weights``; None otherwise, or when
    # its calendar has no rebalance in the search window.
    weights_effective_at: dt.datetime | None = None


def _invalid(message: str) -> ProvidedWeightsError:
    return ProvidedWeightsError("invalid_observation", message)


def normalize_observations(
    observations: Sequence[Mapping[str, Any]],
) -> dict[dt.datetime, dict[str, float]]:
    """``[{observed_at, weights}]`` to ``{UTC time: {asset: weight}}``, oldest first."""
    if not observations:
        raise ProvidedWeightsError("empty_observations", "At least one observation is required.")
    normalized: dict[dt.datetime, dict[str, float]] = {}
    for observation in observations:
        observed_at = observation.get("observed_at")
        if isinstance(observed_at, str):
            try:
                observed_at = dt.datetime.fromisoformat(observed_at)
            except ValueError as exc:
                raise _invalid("An observation time is not an ISO 8601 date-time.") from exc
        if not isinstance(observed_at, dt.datetime):
            raise _invalid("Every observation needs observed_at.")
        if observed_at.tzinfo is None or observed_at.utcoffset() is None:
            raise _invalid("Observation times must carry a timezone.")
        time = observed_at.astimezone(UTC)
        if time in normalized:
            raise _invalid("Two observations have the same time.")
        weights = observation.get("weights")
        if not isinstance(weights, Mapping):
            raise _invalid("Every observation needs weights, keyed by asset identifier.")
        values: dict[str, float] = {}
        for asset, weight in weights.items():
            if not isinstance(asset, str) or not asset.strip() or asset != asset.strip():
                raise _invalid("An asset identifier is empty or not a string.")
            if isinstance(weight, bool) or not isinstance(weight, numbers.Real):
                raise _invalid("Every weight must be a number.")
            if not math.isfinite(float(weight)):
                raise _invalid("Every weight must be a finite number.")
            values[asset] = float(weight)
        normalized[time] = values
    return dict(sorted(normalized.items()))
