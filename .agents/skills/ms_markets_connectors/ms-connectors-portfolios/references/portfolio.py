"""Offline application weights, one scheduled tick, and a retirement refusal."""

from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from ms_markets_connectors.operations.jobs import configuration_command_args, dispatch_portfolios
from ms_markets_connectors.services.ownership import AccountOwner, OwnerPolicy
from ms_markets_connectors.services.transactions import MarketsTransactions
from ms_markets_connectors.services.weights import normalize_observations


@dataclass(frozen=True)
class Configuration:
    uid: str
    account_uid: str
    signal_uid: str
    portfolio_uid: str


@dataclass(frozen=True)
class Policy:
    configurations: dict[str, Configuration]
    calendar: str = "24/7"
    annualization: int = 365

    def build_configuration(self, configuration_uid):
        # Supply a real Markets strategy, valuation and calendar in an engine run.
        return self.configurations[configuration_uid]


def publish(config, owner, account, observations, *, eligible, publish_weights):
    if not account or account["uid"] != config.account_uid:
        raise PermissionError
    OwnerPolicy(PermissionError, PermissionError).require_account_owner(account, owner)
    rows = normalize_observations(observations)
    if any(not weights.keys() <= eligible for weights in rows.values()):
        raise ValueError("Unregistered instrument")
    # Inject services.series.publish_signal_weights in a configured application.
    publish_weights(config.signal_uid, rows, description="Example signal")


def retire(config, transactions, end_local):
    answer = transactions.retire_portfolios([config.portfolio_uid])
    if config.portfolio_uid not in answer.retired:
        return False
    end_local(config.uid)
    return True


if __name__ == "__main__":
    owner = AccountOwner.main_sequence_user(str(uuid4()))
    account = {"uid": str(uuid4()), **owner.column_values()}
    due, busy = [
        Configuration(str(uuid4()), account["uid"], str(uuid4()), str(uuid4())) for _ in range(2)
    ]
    policy = Policy({c.uid: c for c in (due, busy)})
    send = Mock()
    observations = [{"observed_at": "2026-03-10T00:00:00Z", "weights": {"A": 0.0}}]
    publish(
        policy.build_configuration(due.uid),
        owner,
        account,
        observations,
        eligible={"A"},
        publish_weights=send,
    )
    rows = send.call_args.args[1]
    assert list(rows.values()) == [{"A": 0.0}]
    try:
        publish(
            due,
            owner,
            dict(account, uid=str(uuid4())),
            observations,
            eligible={"A"},
            publish_weights=send,
        )
    except PermissionError:
        pass
    else:
        raise AssertionError("Wrong account accepted")
    send.assert_called_once()

    start = Mock(side_effect=lambda job, uids: (str(uuid4()), configuration_command_args(*uids)))
    job = SimpleNamespace(uid=uuid4())
    result = dispatch_portfolios(
        kind="portfolio",
        job=job,
        configurations=[due, busy],
        active={busy.uid},
        preflight_many=lambda configs: {
            c.uid: SimpleNamespace(allowed=True, blockers=[]) for c in configs
        },
        start_run=start,
    )
    start.assert_called_once_with(job, [due.uid])
    assert result["skipped"][0]["configuration_uid"] == busy.uid

    client, end_local = Mock(), Mock()
    registry = MarketsTransactions(lambda: client)
    client.bulk_retire_portfolios.return_value = SimpleNamespace(
        retired=[], failed=[SimpleNamespace(uid=due.portfolio_uid, detail="In use")]
    )
    assert not retire(due, registry, end_local)
    end_local.assert_not_called()
    client.bulk_retire_portfolios.return_value = SimpleNamespace(
        retired=[SimpleNamespace(uid=due.portfolio_uid)], failed=[]
    )
    assert retire(due, registry, end_local)
    end_local.assert_called_once_with(due.uid)
