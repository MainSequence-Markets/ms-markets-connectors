"""Common v1 models. Credential input and venue defaults stay with the provider."""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from mainsequence_command_center import ResourceCollection as MarketsResourceCollection
from mainsequence_command_center import ResourceDiscovery, ResourcePageInfo
from pydantic import BaseModel, ConfigDict, Field, model_validator

OrderStatus = Literal[
    "submitted", "partially_filled", "filled", "cancelled", "rejected", "expired", "failed"
]


class HealthResponse(BaseModel):
    status: Literal["ok"]


class CapabilitySummary(BaseModel):
    key: str
    name: str
    purpose: str
    contents: list[str]
    actions: list[str]
    surfaces: list[str]
    availability: Literal["available", "partial"]


class CapabilityFeature(BaseModel):
    """One capability as a feature flag: ``id`` is the capability key."""

    id: str
    status: Literal["available", "partial"]


class CapabilityCatalogResponse(BaseModel):
    capabilities: list[CapabilitySummary]
    features: list[CapabilityFeature] = Field(
        default_factory=list,
        description="The same catalog as feature flags, for callers that probe one capability.",
    )


class PageInfo(ResourcePageInfo):
    """API schema name for the shared collection page contract."""


class ResourceCollection(MarketsResourceCollection[dict[str, Any]]):
    """API schema name for the shared resource collection contract."""

    page_info: PageInfo = Field(alias="pageInfo")


class ResourceDiscoveryResponse(ResourceDiscovery):
    """API schema name for the shared resource discovery contract."""


class AccountOwnerResponse(BaseModel):
    """Who an account belongs to (ADR 0019): ``(uid, uid)`` for a Main Sequence user, or the
    gateway application's workload User UID and its opaque person id for an external person."""

    model_config = ConfigDict(extra="forbid")

    gateway_uid: str
    user_uid: str


class AccountIdentity(BaseModel):
    model_config = ConfigDict(extra="ignore")

    @model_validator(mode="before")
    @classmethod
    def owner_from_columns(cls, value: Any) -> Any:
        """Build ``owner`` from the registration row's two owner columns."""
        if isinstance(value, dict) and "owner" not in value:
            gateway_uid = value.get("owner_gateway_uid")
            user_uid = value.get("owner_user_uid")
            owner = (
                {"gateway_uid": gateway_uid, "user_uid": user_uid}
                if gateway_uid and user_uid
                else None
            )
            return {**value, "owner": owner}
        return value

    uid: str
    account_uid: str
    unique_identifier: str
    account_name: str
    is_paper: bool
    account_is_active: bool
    # Null only for a registration whose key author was never recorded (revision 0022).
    owner: AccountOwnerResponse | None = None
    status: str | None = None
    currency: str | None = None
    snapshot_time: Any | None = None
    equity: Any | None = None
    cash: Any | None = None
    buying_power: Any | None = None


class AccountResponse(AccountIdentity):
    """Existing broker contract. Legacy producers may omit the managed-key defaults."""

    credential_source: Literal["managed", "imported"] = "managed"
    # False after the owner removed the keys (``credentials_removed``); the keys themselves are
    # never part of a response.
    credentials_stored: bool = True
    credentials_removed: bool = False
    credentials_updated_at: Any | None = None
    credentials_updated_by_user_uid: str | None = None


class AddressAccountResponse(AccountIdentity):
    """Public-address reader. Require an explicit discriminator on the wire."""

    credential_source: Literal["none"]
    credentials_stored: Literal[False] = False
    credentials_removed: Literal[False] = False
    network: str = Field(min_length=1)
    address: str | None = None
    # Public monitoring never depends on separately stored signing credentials.
    api_wallet_address: str | None = None


class HoldingsCaptureRequest(BaseModel):
    """Holdings capture has no relaxations; complete asset registration is mandatory."""

    model_config = ConfigDict(extra="forbid")


class HoldingsCaptureResponse(BaseModel):
    account_uid: str
    holdings_set_uid: str | None
    time_index: Any
    holdings_rows: int
    unresolved_symbols: list[str]


class OrderBatchActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    batch_id: str = Field(min_length=1, max_length=255)


class OrderStateResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    client_order_id: str
    broker_order_id: str | None = None
    status: OrderStatus
    venue_status: str | None = None
    asset_identifier: str
    symbol: str
    side: Literal["buy", "sell"]
    quantity: float
    order_type: str = "market"
    time_in_force: str = "day"
    filled_quantity: float = 0.0
    average_fill_price: float | None = None
    submitted_at: dt.datetime | None = None
    updated_at: dt.datetime | None = None
    message: str | None = None


class OrderBatchResponse(BaseModel):
    """The outcome of a submit, sync or cancel of one batch."""

    model_config = ConfigDict(extra="ignore")

    batch_id: str
    account_uid: str
    status: str
    accepted: bool = True
    message: str | None = None
    warnings: list[str] = Field(default_factory=list)
    holdings_set_uid: str | None = Field(
        default=None, description="The holdings snapshot published after the latest fills."
    )
    holdings_time: dt.datetime | None = Field(
        default=None,
        description=(
            "The time of that snapshot. Its allocation to the account's funds is read from "
            "Markets by this time."
        ),
    )
    orders: list[OrderStateResponse]


class BarConfigurationUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    enabled: bool | None = None
    scheduled: bool | None = Field(
        default=None,
        description="Include the configuration in the daily bars update.",
    )
    account_uid: str | None = None
    asset_source: Literal["assets", "account_holdings", "portfolios"] | None = None
    asset_uids: list[str] | None = None
    frequency_id: str | None = None
    feed: str | None = None
    adjustment: str | None = None

    @model_validator(mode="after")
    def require_change(self) -> BarConfigurationUpdateRequest:
        if not self.model_fields_set:
            raise ValueError("At least one bar-configuration field must be provided.")
        return self


class BarConfigurationResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hash_namespace: str | None = None


class BarConfigurationUpdateActionRequest(BaseModel):
    """An intentionally empty body; the path UID is the complete execution input."""

    model_config = ConfigDict(extra="forbid")


class BarConfigurationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    uid: str
    name: str
    description: str | None
    enabled: bool
    scheduled: bool
    account_uid: str | None = Field(
        default=None, description="The account a feed belongs to; null for a portfolio's own."
    )
    portfolio_configuration_uid: str | None = Field(
        default=None,
        description="The portfolio a portfolio's own configuration belongs to; null for a feed.",
    )
    asset_source: Literal["assets", "account_holdings", "portfolios"]
    asset_uids: list[str]
    frequency_id: str
    feed: str
    adjustment: str
    created_at: dt.datetime
    updated_at: dt.datetime


class BarConfigurationResolutionResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    configuration: BarConfigurationResponse
    dataset: dict[str, Any]
    account_uid: str
    asset_source: Literal["assets", "account_holdings", "portfolios"]
    asset_count: int
    asset_uids: list[str]
    asset_identifiers: list[str]
    source_snapshot: dict[str, Any] | None = None


class BarConfigurationUpdateAcceptedResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    configuration_uid: str
    job_uid: str
    job_run_uid: str
    status: str
    status_url: str
    poll_after_ms: int = 1000


class ConfigurationJobResponse(BaseModel):
    """The workflow-declared Job that runs every configuration of one kind (ADR 0013)."""

    model_config = ConfigDict(extra="forbid")

    uid: str
    schedule_type: Literal["interval", "crontab"] | None
    schedule_every: int | None
    schedule_period: Literal["seconds", "minutes", "hours", "days"] | None
    schedule_expression: str | None
    schedule_timezone: str | None
    schedule_timezone_explicit: bool | None
    schedule_start_time: dt.datetime | None
    cpu_request: str | None
    memory_request: str | None
    max_runtime_seconds: int | None
    spot: bool
    image_status: str | None
    automatic_deployment: bool


class SignalObservationAssetResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_identifier: str
    symbol: str | None
    name: str | None
    weights: list[float | None]


class SignalObservationsResponse(BaseModel):
    """Transposed latest observations for one signal, of a portfolio or a signal definition."""

    model_config = ConfigDict(extra="forbid")

    configuration_uid: str | None = None
    signal_definition_uid: str | None = None
    signal_uid: str
    observation_count: int = Field(ge=0)
    asset_count: int = Field(ge=0)
    time_indexes: list[dt.datetime]
    assets: list[SignalObservationAssetResponse]


class PortfolioRunFirstRebalanceResponse(BaseModel):
    """A run's view of the portfolio's first rebalance, as its summary states it (issue #48)."""

    model_config = ConfigDict(extra="forbid")

    rebalanced: bool = Field(
        description=(
            "True when the run started at or after the first rebalance and Markets holds the "
            "portfolio's weights."
        )
    )
    first_rebalance_at: dt.datetime | None = Field(
        description="The first rebalance; null when the calendar has none in the search window."
    )
    message: str | None = Field(default=None, description="Why the run recorded no weights.")


class PortfolioJobRunResponse(BaseModel):
    """One run of the shared portfolio Job; ``command_args`` select its configuration."""

    model_config = ConfigDict(extra="forbid")

    uid: str
    job_uid: str
    job_name: str
    configuration_uid: str | None
    status: str
    execution_start: dt.datetime | None
    execution_end: dt.datetime | None
    commit_hash: str | None
    runtime_image_uid: str | None
    runtime_image_digest: str | None
    command_args: list[str]
    logs_url: str | None
    failure_message: str | None
    first_rebalance: PortfolioRunFirstRebalanceResponse | None = Field(
        default=None,
        description="The first rebalance as this run saw it; null unless the run succeeded.",
    )


class PortfolioJobRunAcceptedResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    configuration_uid: str
    job_uid: str
    job_run_uid: str
    status: str
    status_url: str
    poll_after_ms: int = 1000


class PortfolioRebalanceConfigurationUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    strategy: Literal["calendar_event_signal", "immediate_signal"] | None = None
    calendar_identifier: str | None = Field(default=None, min_length=1, max_length=255)
    session_label: str | None = Field(default=None, min_length=1, max_length=64)
    rebalance_event: Literal["market_open", "market_close"] | None = None
    event_offset_seconds: int | None = None
    rebalance_cadence: Literal["every_session", "weekly"] | None = None
    rebalance_weekday: int | None = Field(default=None, ge=0, le=6)

    @model_validator(mode="after")
    def require_change(self) -> PortfolioRebalanceConfigurationUpdateRequest:
        if not self.model_fields_set:
            raise ValueError("At least one rebalance configuration field must be provided.")
        return self


class PortfolioRebalanceConfigurationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    uid: str
    name: str
    description: str | None
    strategy: Literal["calendar_event_signal", "immediate_signal"]
    calendar_identifier: str
    session_label: str
    rebalance_event: Literal["market_open", "market_close"]
    event_offset_seconds: int
    rebalance_cadence: Literal["every_session", "weekly"]
    rebalance_weekday: int
    portfolio_configuration_uid: str | None = Field(
        default=None,
        description=(
            "The portfolio this rule was created inline with, and is deleted with (issue #42); "
            "null for a shared rule."
        ),
    )
    created_at: dt.datetime
    updated_at: dt.datetime


class PublishedWeightsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    configuration_uid: str | None = None
    signal_definition_uid: str | None = None
    signal_uid: str
    observation_count: int = Field(ge=1)
    asset_count: int = Field(ge=0)
    first_observed_at: dt.datetime
    last_observed_at: dt.datetime


class PortfolioPublishedWeightsResponse(PublishedWeightsResponse):
    """Weights given to one portfolio, and when they take effect for it (issue #48)."""

    weights_effective_at: dt.datetime | None = Field(
        default=None,
        description=(
            "The rebalance at which the latest of these weights take effect; until then the "
            "portfolio holds the previous ones. Null when the calendar has no rebalance in the "
            "search window."
        ),
    )
    weights_effective_recorded: bool = Field(
        default=False, description="Whether a portfolio run has recorded that rebalance."
    )


class PortfolioLinkedBarsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str | None
    enabled: bool
    scheduled: bool
    account_name: str
    account_environment: Literal["paper", "live"]
    asset_source: Literal["assets", "account_holdings", "portfolios"]
    asset_source_name: str
    asset_count: int | None = Field(default=None, ge=0)
    frequency_id: str
    feed: str
    adjustment: str


class PortfolioLinkedRebalanceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str | None
    strategy: Literal["calendar_event_signal", "immediate_signal"]
    calendar_identifier: str
    session_label: str
    rebalance_event: Literal["market_open", "market_close"]
    event_offset_seconds: int
    rebalance_cadence: Literal["every_session", "weekly"]
    rebalance_weekday: int


class PortfolioValueObservationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    time_index: dt.datetime
    close: float | None
    period_return: float | None
    calculated_close: float | None
    close_time: dt.datetime | None
    cumulative_return: float | None
    drawdown: float | None


class PortfolioPerformanceResponse(BaseModel):
    """Window-scoped return and risk statistics for one canonical Portfolio."""

    model_config = ConfigDict(extra="forbid")

    methodology: Literal["empyrical-reloaded"]
    frequency: Literal["daily"]
    annualization_factor: int = Field(gt=0)
    risk_free_rate: float
    observation_count: int = Field(ge=0)
    return_observation_count: int = Field(ge=0)
    period_start: dt.datetime | None
    period_end: dt.datetime | None
    total_return: float | None
    annualized_return: float | None
    annualized_volatility: float | None
    sharpe_ratio: float | None
    sortino_ratio: float | None
    max_drawdown: float | None
    calmar_ratio: float | None
    best_period_return: float | None
    worst_period_return: float | None
    positive_period_ratio: float | None


class CanonicalPortfolioDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    materialized: bool
    description: str | None
    calendar_name: str | None
    calendar_type: str | None
    calendar_timezone: str | None
    calendar_valid_from: dt.date | None
    calendar_valid_to: dt.date | None
    backtest_price_column: str | None
    observation_count: int = Field(ge=0)
    total_observation_count: int = Field(ge=0)
    history_window_truncated: bool
    latest_observation_at: dt.datetime | None
    latest_close: float | None
    latest_period_return: float | None
    performance: PortfolioPerformanceResponse
    observations: list[PortfolioValueObservationResponse]


class SignalDefinitionCreateRequest(BaseModel):
    """A signal of one account whose weights its application provides (ADR 0028, decision 5)."""

    model_config = ConfigDict(extra="forbid")

    account_uid: str = Field(
        min_length=1, description="The account the signal belongs to; only its owner creates it."
    )
    key: str = Field(
        min_length=1,
        max_length=255,
        description="The application's own stable key for the weights, unique within the account.",
    )
    name: str = Field(min_length=1, max_length=255)
    description: str | None = None


class SignalDefinitionUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None

    @model_validator(mode="after")
    def require_change(self) -> SignalDefinitionUpdateRequest:
        if not self.model_fields_set:
            raise ValueError("At least one signal definition field must be provided.")
        return self


class SignalDefinitionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    uid: str
    account_uid: str
    key: str
    name: str
    description: str | None
    signal_uid: str = Field(description="UID of the Main Sequence signal the weights publish to.")
    portfolio_count: int = Field(ge=0, description="The account's portfolios that follow it.")
    created_at: dt.datetime
    updated_at: dt.datetime


class PortfolioProvidedWeightsResponse(BaseModel):
    """The signal of the weights the portfolio was given, on its detail."""

    model_config = ConfigDict(extra="forbid")

    signal_uid: str
    first_observation_at: dt.datetime | None
    last_observation_at: dt.datetime | None
    asset_count: int = Field(ge=0)


class JobRunFailureResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: Literal["job_run_failed"]
    message: str
    retryable: bool = False


class JobRunStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    uid: str
    job_uid: str
    job_name: str
    configuration_uid: str | None
    status: str
    execution_start: dt.datetime | None
    execution_end: dt.datetime | None
    commit_hash: str | None
    runtime_image_uid: str | None
    runtime_image_digest: str | None
    command_args: list[str]
    logs_url: str | None
    error: JobRunFailureResponse | None


class MarketDataDatasetResponse(BaseModel):
    uid: str
    key: str
    identifier: str
    physical_table: str
    frequency_id: str
    feed: str
    adjustment: str
    cadence: str
    columns: list[str]
    row_count: int
    earliest_observation: Any | None = None
    latest_observation: Any | None = None
