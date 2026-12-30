"""Optional managed-account HTTP contracts. Owners are derived from request identity."""

from typing import Annotated, Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StrictBool,
    model_validator,
)

RequestUid = Annotated[str, Field(min_length=1, max_length=64)]
Count = Annotated[int, Field(ge=0)]
Environment = Literal["paper", "live"]


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, str_strip_whitespace=True)


class ManagedCredentials(_Input):
    source: Literal["managed"]
    api_key: SecretStr = Field(min_length=1, repr=False)
    secret_key: SecretStr = Field(min_length=1, repr=False)

    @model_validator(mode="after")
    def require_distinct_keys(self):
        public, private = (
            self.api_key.get_secret_value().strip(),
            self.secret_key.get_secret_value().strip(),
        )
        if not public or not private or public == private:
            raise ValueError("Provide two distinct credentials.")
        return self


class ManagedRegistration(_Input):
    account_name: str = Field(min_length=1, max_length=255)
    environment: Environment
    credentials: ManagedCredentials
    key_request_uid: RequestUid | None = None


class AccountPatch(_Input):
    account_name: str | None = Field(default=None, min_length=1, max_length=255)
    account_is_active: StrictBool | None = None
    credentials: ManagedCredentials | None = None
    key_request_uid: RequestUid | None = None

    @model_validator(mode="after")
    def require_change(self):
        if not self.model_fields_set or any(
            getattr(self, name) is None for name in self.model_fields_set
        ):
            raise ValueError("Send only fields being changed.")
        if self.key_request_uid and self.credentials is None:
            raise ValueError("A rotation request needs replacement credentials.")
        return self


class AccountKeyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    uid: RequestUid
    action: Literal["register", "rotate"]
    account_name: str | None
    environment: Environment
    account_uid: str | None
    status: Literal["pending", "completed", "cancelled", "expired"]
    created_at: AwareDatetime
    expires_at: AwareDatetime
    completed_at: AwareDatetime | None

    @model_validator(mode="after")
    def check_target(self):
        # Registration has no target until the provider records the new account.
        needs_account = self.action == "rotate" or self.status == "completed"
        if needs_account and not (self.account_uid or "").strip():
            raise ValueError("Missing account for key request.")
        if not needs_account and self.account_uid is not None:
            raise ValueError("Unexpected account for key request.")
        return self


class AccountKeyRequests(BaseModel):
    items: list[AccountKeyRequest]


class AccountKeysRemoved(BaseModel):
    account_uid: str
    keys_removed: bool


class AccountDeletionReview(BaseModel):
    account_uid: str
    allowed: bool
    blockers: list[str]
    warnings: list[str]
    portfolio_count: Count
    signal_definition_count: Count
    bars_feed_count: Count
    ended_portfolio_count: Count


class AccountDeleted(BaseModel):
    account_uid: str
    deleted: bool
    ended_portfolio_count: Count
    deleted_portfolio_uids: list[str]
    kept_portfolio_uids: list[str]
    deleted_signal_uids: list[str]
    kept_signal_uids: list[str]
    markets: dict[str, Any] | None = None
