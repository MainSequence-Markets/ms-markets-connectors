"""Provider-independent assertions. Call only with application test clients."""

from collections.abc import Collection

from ..contracts.account_sync import ACCOUNT_SYNC_PATH, OPERATION_PATH, AccountSyncOperation
from ..contracts.resources import CapabilityCatalogResponse

_REQUIRED = {
    ("GET", "/v1/project-state/capabilities"),
    ("POST", ACCOUNT_SYNC_PATH),
    ("GET", OPERATION_PATH),
}


def assert_reader_surface(app, *, additional: Collection[tuple[str, str]] = ()):
    """Compare OpenAPI to an explicit allowlist, without importing provider internals."""
    declared = {
        (method.upper(), path)
        for path, spec in app.openapi()["paths"].items()
        for method in spec
        if method.lower() in {"get", "post", "put", "delete", "patch", "head", "options", "trace"}
    }
    expected = _REQUIRED.union(additional)
    if declared != expected:
        raise AssertionError(
            f"Missing operations: {sorted(expected - declared)}. "
            f"Unexpected operations: {sorted(declared - expected)}."
        )


def assert_reader_readback(owner, other, anonymous, operation: AccountSyncOperation):
    """Check identity and readback after capture. Only issues GET requests."""
    path = OPERATION_PATH.format(operation_uid=operation.operation_uid)
    discovery = "/v1/project-state/capabilities"
    for endpoint in (discovery, path):
        if anonymous.get(endpoint).status_code not in (401, 403):
            raise AssertionError("Anonymous read was not refused")
    if other.get(path).status_code != 404:
        raise AssertionError("A different owner must receive 404")
    response = owner.get(discovery)
    if response.status_code != 200:
        raise AssertionError("Discovery failed")
    catalog = CapabilityCatalogResponse.model_validate(response.json())
    if not any(item.id == "accounts" for item in catalog.features):
        raise AssertionError("Expected accounts in discovery")
    result = owner.get(path)
    if result.status_code != 200 or AccountSyncOperation.model_validate(result.json()) != operation:
        raise AssertionError("The saved operation did not round-trip")
