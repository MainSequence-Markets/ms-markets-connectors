"""Bind common argument groups to local command handlers."""

import argparse


def account_list_parser(parser: argparse.ArgumentParser, handler) -> None:
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--search")
    parser.add_argument("--active", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--ordering", default="account_name")
    parser.set_defaults(handler=handler)


def account_get_parser(parser: argparse.ArgumentParser, handler) -> None:
    parser.add_argument("account_uid")
    parser.set_defaults(handler=handler)


def account_refresh_parser(parser: argparse.ArgumentParser, handler) -> None:
    parser.add_argument("account_uid")
    parser.set_defaults(handler=handler)


def account_remove_keys_parser(parser: argparse.ArgumentParser, handler) -> None:
    parser.description = (
        "Clear the account's stored keys; the owner, the account and all it owns stay. Dry run "
        "without --execute."
    )
    parser.add_argument("account_uid")
    parser.add_argument("--execute", action="store_true")
    parser.set_defaults(handler=handler)


def account_delete_parser(parser: argparse.ArgumentParser, handler) -> None:
    parser.description = (
        "Delete the account and everything it owns: portfolios, bars feeds, signals and its "
        "whole Markets history (ADR 0028). Without --execute, only the preflight."
    )
    parser.add_argument("account_uid")
    parser.add_argument("--execute", action="store_true")
    parser.set_defaults(handler=handler)


def portfolios_list_parser(parser: argparse.ArgumentParser, handler) -> None:
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--search")
    parser.add_argument("--account-uid")
    parser.add_argument("--signal-definition-uid")
    parser.add_argument("--ordering", default="name")
    parser.set_defaults(handler=handler)


def portfolios_get_parser(parser: argparse.ArgumentParser, handler) -> None:
    parser.add_argument("configuration_uid")
    parser.set_defaults(handler=handler)


def portfolios_delete_parser(parser: argparse.ArgumentParser, handler) -> None:
    parser.add_argument("configuration_uid")
    parser.add_argument("--execute", action="store_true")
    parser.set_defaults(handler=handler)


def portfolios_action_parser(parser: argparse.ArgumentParser, handler) -> None:
    parser.add_argument("configuration_uid")
    parser.set_defaults(handler=handler)


def portfolios_runs_parser(parser: argparse.ArgumentParser, handler) -> None:
    parser.add_argument("configuration_uid")
    parser.add_argument("--limit", type=int, default=25)
    parser.set_defaults(handler=handler)


def portfolios_rebalance_list_parser(parser: argparse.ArgumentParser, handler) -> None:
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--search")
    parser.add_argument("--ordering", default="name")
    parser.set_defaults(handler=handler)


def portfolios_rebalance_get_parser(parser: argparse.ArgumentParser, handler) -> None:
    parser.add_argument("configuration_uid")
    parser.set_defaults(handler=handler)


def portfolios_rebalance_update_parser(parser: argparse.ArgumentParser, handler) -> None:
    parser.add_argument("configuration_uid")
    parser.add_argument("--name")
    parser.add_argument("--description")
    parser.add_argument("--strategy", choices=("calendar_event_signal", "immediate_signal"))
    parser.add_argument("--calendar-identifier")
    parser.add_argument("--session-label")
    parser.add_argument("--rebalance-event", choices=("market_open", "market_close"))
    parser.add_argument("--event-offset-seconds", type=int)
    parser.add_argument("--rebalance-cadence", choices=("every_session", "weekly"))
    parser.add_argument("--rebalance-weekday", type=int, choices=range(7))
    parser.set_defaults(handler=handler)


def portfolios_rebalance_delete_parser(parser: argparse.ArgumentParser, handler) -> None:
    parser.add_argument("configuration_uid")
    parser.add_argument("--execute", action="store_true")
    parser.set_defaults(handler=handler)


def bars_configuration_list_parser(parser: argparse.ArgumentParser, handler) -> None:
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--search")
    parser.add_argument("--enabled", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--scheduled", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--asset-source", choices=("assets", "account_holdings", "portfolios"))
    parser.add_argument("--ordering", default="name")
    parser.set_defaults(handler=handler)


def bars_configuration_get_parser(parser: argparse.ArgumentParser, handler) -> None:
    parser.add_argument("configuration_uid")
    parser.set_defaults(handler=handler)


def bars_configuration_delete_parser(parser: argparse.ArgumentParser, handler) -> None:
    parser.add_argument("configuration_uid")
    parser.add_argument("--execute", action="store_true")
    parser.set_defaults(handler=handler)


def bars_dataset_list_parser(parser: argparse.ArgumentParser, handler) -> None:
    parser.add_argument("--ordering", default="frequency_id")
    parser.set_defaults(handler=handler)


def bars_dataset_get_parser(parser: argparse.ArgumentParser, handler) -> None:
    parser.add_argument("dataset_uid")
    parser.set_defaults(handler=handler)


def bars_prices_parser(parser: argparse.ArgumentParser, handler) -> None:
    parser.add_argument("--dataset-uid", required=True)
    parser.add_argument("--asset-uids")
    parser.add_argument("--asset-identifiers")
    parser.add_argument("--start")
    parser.add_argument("--end")
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--ordering", default="-time_index")
    parser.set_defaults(handler=handler)
