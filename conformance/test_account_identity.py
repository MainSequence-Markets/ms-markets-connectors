from __future__ import annotations

import unittest

from adapter import provider

api_key_fingerprint = provider.module("account").api_key_fingerprint
build_account_unique_identifier = provider.module("account").build_account_unique_identifier
environment_for_is_paper = provider.module("account").environment_for_is_paper


class AccountIdentityTests(unittest.TestCase):
    def test_unique_identifier_requires_account_number(self) -> None:
        with self.assertRaises(ValueError):
            build_account_unique_identifier(account_number="   ", is_paper=False)

    def test_api_key_fingerprint_is_stable_16_hex(self) -> None:
        fingerprint = api_key_fingerprint("PKTESTKEY123")
        self.assertEqual(len(fingerprint), 16)
        self.assertEqual(fingerprint, api_key_fingerprint("PKTESTKEY123"))
        self.assertNotEqual(fingerprint, api_key_fingerprint("PKOTHERKEY"))

    def test_api_key_fingerprint_requires_key(self) -> None:
        with self.assertRaises(ValueError):
            api_key_fingerprint("")

    def test_environment_label(self) -> None:
        self.assertEqual(environment_for_is_paper(True), "paper")
        self.assertEqual(environment_for_is_paper(False), "live")


if __name__ == "__main__":
    unittest.main()
