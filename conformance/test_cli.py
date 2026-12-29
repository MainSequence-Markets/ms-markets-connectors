from __future__ import annotations

import contextlib
import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from adapter import provider

build_parser = provider.module("cli.main").build_parser
main = provider.module("cli.main").main


class CliTests(unittest.TestCase):
    def test_asset_register_requires_registered_account_uid(self) -> None:
        with self.assertRaises(SystemExit):
            main(["asset", "register", "--symbols", "AAPL"])

    def test_asset_register_accepts_only_exact_symbols_without_seed_expansion(self) -> None:
        parser = build_parser()
        asset_parser = next(
            action.choices["asset"]
            for action in parser._actions
            if hasattr(action, "choices") and action.choices and "asset" in action.choices
        )
        register_parser = next(
            action.choices["register"]
            for action in asset_parser._actions
            if hasattr(action, "choices") and action.choices and "register" in action.choices
        )
        options = {
            option for action in register_parser._actions for option in action.option_strings
        }

        self.assertIn("--symbols", options)
        self.assertNotIn("--include-non-tradable", options)
        self.assertNotIn("--seed-tickers", options)
        self.assertNotIn("--component-provider", options)

    def test_market_data_update_requires_only_stored_configuration_uid(self) -> None:
        node = SimpleNamespace()
        summary = {"dataset": {"uid": "dataset-uid"}, "account_uid": "account-uid"}
        with patch(
            f"{provider.package}.market_data.build_market_data_update",
            return_value=(node, summary),
        ) as build:
            exit_code = main(
                [
                    "market-data",
                    "update",
                    "--configuration-uid",
                    "configuration-uid",
                ]
            )
        self.assertEqual(exit_code, 0)
        build.assert_called_once_with(
            configuration_uid="configuration-uid",
            hash_namespace=None,
        )

    def test_bar_configuration_update_can_leave_the_daily_run(self) -> None:
        row = SimpleNamespace(
            model_dump=lambda mode=None: {"uid": "configuration-uid", "scheduled": False}
        )
        with (
            patch(
                f"{provider.package}.market_data.update_bar_configuration", return_value=row
            ) as update,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            exit_code = main(
                [
                    "market-data",
                    "bar-configuration",
                    "update",
                    "configuration-uid",
                    "--no-scheduled",
                ]
            )

        self.assertEqual(exit_code, 0)
        update.assert_called_once_with("configuration-uid", scheduled=False)

    def test_portfolio_delete_retires_the_portfolio_then_deletes_the_configuration(self) -> None:
        row = SimpleNamespace(uid="configuration-uid")
        removal = SimpleNamespace(
            summary=lambda: {
                "configuration_uid": "configuration-uid",
                "deleted": True,
                "portfolio": {"uid": "portfolio-uid", "state": "retired"},
            }
        )
        stdout = io.StringIO()
        with (
            patch(f"{provider.package}.portfolios.get_portfolio_configuration", return_value=row),
            patch(
                f"{provider.package}.portfolios.provided_weights.end_portfolio_configuration",
                return_value=removal,
            ) as end,
            contextlib.redirect_stdout(stdout),
        ):
            self.assertEqual(main(["portfolio", "delete", "configuration-uid"]), 0)
            end.assert_not_called()
            self.assertIn("will be retired", json.loads(stdout.getvalue())["detail"])
            stdout.truncate(0)
            stdout.seek(0)

            self.assertEqual(main(["portfolio", "delete", "configuration-uid", "--execute"]), 0)

        end.assert_called_once_with(row)
        self.assertEqual(json.loads(stdout.getvalue())["portfolio"]["state"], "retired")

    def test_portfolio_delete_reports_a_portfolio_an_account_targets(self) -> None:
        ProvidedWeightsError = provider.module("portfolios.provided_weights").ProvidedWeightsError

        refusal = ProvidedWeightsError(
            "portfolio_in_account_target", "An account's current target names it.", status_code=409
        )
        stderr = io.StringIO()
        with (
            patch(
                f"{provider.package}.portfolios.get_portfolio_configuration",
                return_value=SimpleNamespace(uid="configuration-uid"),
            ),
            patch(
                f"{provider.package}.portfolios.provided_weights.end_portfolio_configuration",
                side_effect=refusal,
            ),
            contextlib.redirect_stderr(stderr),
        ):
            exit_code = main(["portfolio", "delete", "configuration-uid", "--execute"])

        self.assertEqual(exit_code, 2)
        error = json.loads(stderr.getvalue())["error"]
        self.assertEqual(error["code"], "action_blocked")
        self.assertIn("current target", error["message"])

    def test_unexpected_provider_error_is_sanitized(self) -> None:
        stderr = io.StringIO()
        sensitive = "raw-secret-value"
        with (
            patch(
                f"{provider.package}.portfolios.get_portfolio_configuration",
                side_effect=RuntimeError(f"upstream headers contained {sensitive}"),
            ),
            contextlib.redirect_stderr(stderr),
        ):
            exit_code = main(["portfolio", "get", "configuration-uid"])

        self.assertEqual(exit_code, 2)
        self.assertNotIn(sensitive, stderr.getvalue())
        self.assertIn("dependency_unavailable", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
