"""CLI flags for persisted bars profiles."""

import argparse


def parse_csv(raw_value: str) -> list[str]:
    values = [value.strip() for value in raw_value.split(",") if value.strip()]
    if not values:
        raise ValueError("At least one value must be provided.")
    return list(dict.fromkeys(values))


def parse_tickers(raw_value: str) -> list[str]:
    return [value.upper() for value in parse_csv(raw_value)]


def _add_configuration_values(parser: argparse.ArgumentParser, *, required: bool) -> None:
    parser.add_argument("--name", required=required)
    parser.add_argument("--description")
    parser.add_argument("--account-uid", required=required)
    # A feed of an account; a portfolio's own configuration is made with the portfolio (ADR 0028).
    # A `portfolios` feed prices the portfolios not yet adopted that name it, as before.
    parser.add_argument(
        "--asset-source",
        required=required,
        choices=("assets", "account_holdings", "portfolios"),
    )
    parser.add_argument("--asset-uids", help="Comma-separated Asset UIDs for the assets source.")
    parser.add_argument("--frequency", required=required)
    parser.add_argument("--feed", required=required)
    parser.add_argument("--adjustment", required=required)
    parser.add_argument(
        "--enabled",
        action=argparse.BooleanOptionalAction,
        default=True if required else None,
    )
    parser.add_argument(
        "--scheduled",
        action=argparse.BooleanOptionalAction,
        default=True if required else None,
        help=(
            "Include the configuration in the daily bars update; --no-scheduled leaves it to "
            "on-demand runs."
        ),
    )
