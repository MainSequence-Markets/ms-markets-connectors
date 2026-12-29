from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from adapter import provider

fail_asset_registration_operation = provider.module(
    "operations.asset_registration"
).fail_asset_registration_operation
registration_steps = provider.module("operations.asset_registration").registration_steps


class AssetRegistrationOperationTests(unittest.TestCase):
    def test_plan_and_execute_steps_match_real_orchestration_boundaries(self) -> None:
        self.assertEqual(
            [step["key"] for step in registration_steps("plan")],
            [
                "prepare_scope",
                "resolve_account",
                f"load_{provider.name}_assets",
                f"resolve_{provider.name}_identities",
                "enrich_openfigi_details",
                "check_existing_assets",
                "finalize_plan",
            ],
        )
        self.assertEqual(
            [step["key"] for step in registration_steps("execute")],
            [
                "prepare_scope",
                "resolve_account",
                f"load_{provider.name}_assets",
                f"resolve_{provider.name}_identities",
                "enrich_openfigi_details",
                "check_existing_assets",
                "register_assets",
                "finalize_result",
            ],
        )

    def test_failed_step_marks_future_steps_skipped(self) -> None:
        operation = SimpleNamespace(
            uid="11111111-1111-4111-8111-111111111111", steps=registration_steps("execute")
        )
        with (
            patch(
                f"{provider.package}.operations.asset_registration.AssetRegistrationOperation.update",
                return_value=operation,
            ) as update_operation,
        ):
            fail_asset_registration_operation(
                operation,
                step_key=f"resolve_{provider.name}_identities",
                error={
                    "code": "provider_failure",
                    "message": "Provider failed.",
                    "retryable": True,
                },
            )

        steps = update_operation.call_args.args[1]["steps"]

        self.assertEqual(steps[3]["status"], "failed")
        self.assertEqual(steps[3]["message"], "Provider failed.")
        self.assertEqual(steps[4]["status"], "skipped")
        self.assertEqual(steps[5]["status"], "skipped")
        self.assertEqual(steps[6]["status"], "skipped")
        self.assertEqual(steps[7]["status"], "skipped")


if __name__ == "__main__":
    unittest.main()
