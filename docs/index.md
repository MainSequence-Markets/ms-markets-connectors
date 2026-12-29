# Markets Connectors

Install the [Python package](https://pypi.org/project/ms-markets-connectors/) to
call a broker through its existing API or implement another provider. The
library uses the caller's authenticated transport. Each provider owns its
credentials, authorization, deployment and order placement.

```sh
python -m pip install ms-markets-connectors
```

To discover a provider, pass a session bound to its API.

```python
from ms_markets_connectors.client import ConnectorClient

def available_features(session):
    catalog = ConnectorClient(session).capabilities()
    return [feature.id for feature in catalog.features if feature.status == "available"]
```

- [Account sync](account_sync.md) describes the operation, its result and deferred allocation.
- [Provider authoring and migration](migration.md) covers a report-only provider and replay safety.
- [Releasing](releasing.md) explains how development and stable versions reach PyPI.
- [ADR 0036](adrs/0036_ms_markets_connectors.md) defines the ownership boundaries.
- [Implementation and rollout](implementation_tasks/0036_ms_markets_connectors.md) records verification and remaining checks.
