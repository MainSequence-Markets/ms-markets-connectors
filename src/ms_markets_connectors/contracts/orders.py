from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class OrderLegRequest(BaseModel):
    """One market order of a batch."""

    model_config = ConfigDict(extra="forbid")

    client_order_id: str = Field(
        min_length=1,
        max_length=128,
        description="The caller's idempotency key for this order; unique within the account.",
    )
    asset_identifier: str = Field(
        min_length=1,
        max_length=255,
        description="The registered asset's unique identifier.",
    )
    symbol: str = Field(min_length=1, max_length=64)
    side: Literal["buy", "sell"]
    quantity: float = Field(
        gt=0, allow_inf_nan=False, description="Positive units subject to provider quantity limits."
    )
    order_type: Literal["market"] = "market"
    time_in_force: Literal["day"] = "day"


class OrderBatchSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    batch_id: str = Field(
        min_length=1,
        max_length=255,
        description="The caller's batch identifier; the ms-markets OrderManager unique identifier.",
    )
    orders: list[OrderLegRequest] = Field(min_length=1, max_length=200)
    queue_when_closed: bool = Field(
        default=False,
        description="Permit closed-market preflight when the provider supports queued orders.",
    )
