"""One explicitly authorized deployment per client. No automatic mutation retries."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from typing import Any, Literal, Protocol
from uuid import UUID

from mainsequence_command_center import BulkActionPreflightResponse
from pydantic import BaseModel, ValidationError

from ..contracts.account_sync import ACCOUNT_SYNC_PATH, OPERATION_PATH, AccountSyncOperation
from ..contracts.explorer import AccountRecord, ExplorerCatalog
from ..contracts.orders import OrderBatchSubmitRequest
from ..contracts.resources import (
    AccountResponse,
    AddressAccountResponse,
    BarConfigurationResponse,
    BarConfigurationUpdateAcceptedResponse,
    JobRunStatusResponse,
    OrderBatchActionRequest,
    OrderBatchResponse,
    PortfolioJobRunAcceptedResponse,
    ResourceCollection,
    ResourceDiscoveryResponse,
    SignalObservationsResponse,
)


class Response(Protocol):
    status_code: int

    def json(self) -> Any: ...


class Transport(Protocol):
    def request(self, method: str, path: str, **kwargs: Any) -> Response: ...


class ConnectorError(RuntimeError):
    """No provider response, arguments or request headers in the public error."""

    def __init__(self, status: int):
        self.status = status
        super().__init__(f"Connector request refused (HTTP {status}).")


class InvalidResponse(ValueError):
    """The selected deployment did not return the expected wire contract."""


class OperationMismatch(ValueError):
    """A response belongs to a different request."""


class ReleaseTransport:
    """Supply the SDK release object and a requests-compatible HTTP client."""

    def __init__(self, release, http):
        self.release = release
        self.http = http

    def request(self, method: str, path: str, *, timeout: float, **kwargs) -> Response:
        with self.release.call(method, path, timeout=timeout) as call:
            reply = self.http.request(
                method, call.url, headers=call.headers, timeout=call.timeout, **kwargs
            )
            call.record(reply)
            return reply


def _uid(value: UUID | str) -> str:
    return str(UUID(str(value)))


class ConnectorClient:
    """A transport is a caller-owned authenticated session with a fixed base URL, or ReleaseTransport."""

    def __init__(
        self, transport: Transport, *, timeout: float = 60, clock=time.monotonic, sleep=time.sleep
    ):
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.transport = transport
        self.timeout = timeout
        self.clock = clock
        self.sleep = sleep

    def _send[T: BaseModel](
        self,
        model: type[T],
        path: str,
        *,
        method: str = "GET",
        body: BaseModel | None = None,
        params: Mapping[str, Any] | None = None,
        timeout: float | None = None,
        codes=(200,),
    ) -> T:
        kwargs = {}
        if body is not None:
            kwargs["json"] = body.model_dump(mode="json", by_alias=True, exclude_unset=True)
        if params:
            kwargs["params"] = params
        reply = self.transport.request(
            method,
            path,
            timeout=self.timeout if timeout is None else min(timeout, self.timeout),
            **kwargs,
        )
        if reply.status_code not in codes:
            raise ConnectorError(reply.status_code)
        try:
            return model.model_validate(reply.json())
        except (ValidationError, ValueError, TypeError):
            raise InvalidResponse("The connector returned a malformed response.") from None

    def capabilities(self) -> ExplorerCatalog:
        return self._send(ExplorerCatalog, "/v1/project-state/capabilities")

    def sync_account(self, account_uid: str | UUID) -> AccountSyncOperation:
        uid = _uid(account_uid)
        result = self._send(
            AccountSyncOperation,
            ACCOUNT_SYNC_PATH.format(account_uid=uid),
            method="POST",
            codes=(200, 202),
        )
        if result.request.account_uid != uid:
            raise OperationMismatch("Unexpected account in sync response.")
        return result

    def operation(
        self, operation_uid: str | UUID, *, timeout: float | None = None
    ) -> AccountSyncOperation:
        uid = _uid(operation_uid)
        result = self._send(
            AccountSyncOperation, OPERATION_PATH.format(operation_uid=uid), timeout=timeout
        )
        if result.operation_uid != uid:
            raise OperationMismatch("Unexpected operation in poll response.")
        return result

    def wait(
        self,
        operation: AccountSyncOperation,
        *,
        timeout: float = 60,
        cancelled: Callable[[], bool] | None = None,
    ) -> AccountSyncOperation:
        deadline = self.clock() + timeout
        current = operation
        while current.status in {"queued", "running"}:
            if cancelled and cancelled():
                raise InterruptedError("Polling cancelled.")
            delay = max(0.01, current.poll_after_ms / 1000)
            if self.clock() + delay >= deadline:
                raise TimeoutError("Sync still running.")
            self.sleep(delay)
            if cancelled and cancelled():
                raise InterruptedError("Polling cancelled.")
            remaining = deadline - self.clock()
            if remaining <= 0:
                raise TimeoutError("Sync still running.")
            current = self.operation(operation.operation_uid, timeout=remaining)
            if current.request.account_uid != operation.request.account_uid:
                raise OperationMismatch("Unexpected account in poll response.")
        return current

    def discovery(
        self,
        resource: Literal[
            "assets",
            "accounts",
            "market-data/bar-configurations",
            "portfolio-configurations",
            "signal-definitions",
        ],
    ) -> ResourceDiscoveryResponse:
        if resource not in {
            "assets",
            "accounts",
            "market-data/bar-configurations",
            "portfolio-configurations",
            "signal-definitions",
        }:
            raise ValueError("Unknown discovery resource")
        return self._send(ResourceDiscoveryResponse, f"/v1/{resource}/discovery")

    def accounts(self, **filters) -> ResourceCollection:
        return self._send(ResourceCollection, "/v1/accounts", params=filters)

    def account(self, uid: str | UUID) -> AccountResponse | AddressAccountResponse:
        account = self._send(AccountRecord, f"/v1/accounts/{_uid(uid)}").root
        if str(account.account_uid) != _uid(uid):
            raise OperationMismatch("Unexpected account in account response.")
        return account

    def assets(self, **filters) -> ResourceCollection:
        return self._send(ResourceCollection, "/v1/assets", params=filters)

    def holdings(
        self, account_uid: str | UUID, *, latest: bool = True, **filters
    ) -> ResourceCollection:
        path = f"/v1/accounts/{_uid(account_uid)}/holdings"
        return self._send(ResourceCollection, path + ("/latest" if latest else ""), params=filters)

    def bars(self, **filters) -> ResourceCollection:
        return self._send(ResourceCollection, "/v1/market-data/bar-configurations", params=filters)

    def bar_configuration(self, uid: str | UUID) -> BarConfigurationResponse:
        return self._send(
            BarConfigurationResponse, f"/v1/market-data/bar-configurations/{_uid(uid)}"
        )

    def update_bars(self, uid: str | UUID) -> BarConfigurationUpdateAcceptedResponse:
        return self._send(
            BarConfigurationUpdateAcceptedResponse,
            f"/v1/market-data/bar-configurations/{_uid(uid)}/actions/update",
            method="POST",
            codes=(202,),
        )

    def portfolios(self, **filters) -> ResourceCollection:
        return self._send(ResourceCollection, "/v1/portfolio-configurations", params=filters)

    def run_portfolio(self, uid: str | UUID) -> PortfolioJobRunAcceptedResponse:
        return self._send(
            PortfolioJobRunAcceptedResponse,
            f"/v1/portfolio-configurations/{_uid(uid)}/actions/run",
            method="POST",
            codes=(202,),
        )

    def portfolio_weights(self, uid: str | UUID, **filters) -> SignalObservationsResponse:
        return self._send(
            SignalObservationsResponse,
            f"/v1/portfolio-configurations/{_uid(uid)}/weights",
            params=filters,
        )

    def job_run(self, uid: str | UUID) -> JobRunStatusResponse:
        return self._send(JobRunStatusResponse, f"/v1/operations/job-runs/{_uid(uid)}")

    def orders(self, account_uid: str | UUID, **filters) -> ResourceCollection:
        return self._send(
            ResourceCollection, f"/v1/accounts/{_uid(account_uid)}/orders", params=filters
        )

    def preflight_orders(
        self, account_uid: str | UUID, request: OrderBatchSubmitRequest
    ) -> BulkActionPreflightResponse:
        return self._send(
            BulkActionPreflightResponse,
            f"/v1/accounts/{_uid(account_uid)}/orders/actions/submit/preflight",
            method="POST",
            body=request,
        )

    def submit_orders(
        self, account_uid: str | UUID, request: OrderBatchSubmitRequest
    ) -> OrderBatchResponse:
        return self._send(
            OrderBatchResponse,
            f"/v1/accounts/{_uid(account_uid)}/orders/actions/submit",
            method="POST",
            body=request,
        )

    def sync_orders(self, account_uid: str | UUID, *, batch_id: str) -> OrderBatchResponse:
        return self._send(
            OrderBatchResponse,
            f"/v1/accounts/{_uid(account_uid)}/orders/actions/sync",
            method="POST",
            body=OrderBatchActionRequest(batch_id=batch_id),
        )

    def cancel_orders(self, account_uid: str | UUID, *, batch_id: str) -> OrderBatchResponse:
        return self._send(
            OrderBatchResponse,
            f"/v1/accounts/{_uid(account_uid)}/orders/actions/cancel",
            method="POST",
            body=OrderBatchActionRequest(batch_id=batch_id),
        )
