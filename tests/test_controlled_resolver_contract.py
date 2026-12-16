"""Contract tests for per-request DNS answer-set validation.

These tests use a deterministic resolver fixture, not a live DNS server. They
prove only that callers re-resolve and revalidate each supplied synthetic set.
"""
import unittest

from security_poc.egress_contract import EgressPlanRejected, build_pinned_connection_plan
from security_poc.iana_registry import IanaSpecialPurposeRegistry
from tests.fixtures.controlled_resolver import ControlledResolverError, ScriptedResolver


REGISTRY = IanaSpecialPurposeRegistry.from_csv(
    "Address Block,Destination,Globally Reachable\n"
    "8.8.8.0/24,True,True\n"
    "10.0.0.0/8,False,False\n"
    "2606:4700::/32,True,True\n"
)


class ControlledResolverContractTests(unittest.TestCase):
    def test_new_request_re_resolves_and_rejects_public_to_private_rebinding(self):
        resolver = ScriptedResolver(
            {"rebind.aksi.test": [["8.8.8.8"], ["10.0.0.7"]]}
        )

        first_answers = resolver.resolve_all("rebind.aksi.test")
        first_plan = build_pinned_connection_plan(
            "rebind.aksi.test", 443, first_answers, iana_registry=REGISTRY
        )
        self.assertEqual(first_plan.connect_ip, "8.8.8.8")

        second_answers = resolver.resolve_all("rebind.aksi.test")
        with self.assertRaises(EgressPlanRejected):
            build_pinned_connection_plan(
                "rebind.aksi.test", 443, second_answers, iana_registry=REGISTRY
            )

        self.assertEqual(resolver.queries, ["rebind.aksi.test", "rebind.aksi.test"])

    def test_complete_mixed_a_and_aaaa_set_is_rejected(self):
        resolver = ScriptedResolver(
            {
                "mixed.aksi.test": [
                    ["8.8.8.8", "2606:4700:4700::1111", "10.0.0.7"]
                ]
            }
        )
        answers = resolver.resolve_all("mixed.aksi.test")
        with self.assertRaises(EgressPlanRejected):
            build_pinned_connection_plan(
                "mixed.aksi.test", 443, answers, iana_registry=REGISTRY
            )

    def test_complete_public_a_and_aaaa_set_is_preserved(self):
        resolver = ScriptedResolver(
            {
                "dualstack.aksi.test": [
                    ["8.8.8.8", "2606:4700:4700::1111"]
                ]
            }
        )
        answers = resolver.resolve_all("dualstack.aksi.test")
        plan = build_pinned_connection_plan(
            "dualstack.aksi.test", 443, answers, iana_registry=REGISTRY
        )
        self.assertEqual(
            set(plan.approved_addresses),
            {"8.8.8.8", "2606:4700:4700::1111"},
        )

    def test_missing_answer_sequence_fails_closed(self):
        resolver = ScriptedResolver({"empty.aksi.test": []})
        with self.assertRaises(ControlledResolverError):
            resolver.resolve_all("empty.aksi.test")

    def test_each_hostname_has_independent_answer_sequence(self):
        resolver = ScriptedResolver(
            {
                "one.aksi.test": [["8.8.8.8"]],
                "two.aksi.test": [["10.0.0.7"]],
            }
        )
        self.assertEqual(resolver.resolve_all("one.aksi.test"), ("8.8.8.8",))
        self.assertEqual(resolver.resolve_all("two.aksi.test"), ("10.0.0.7",))
        self.assertEqual(
            resolver.queries, ["one.aksi.test", "two.aksi.test"]
        )


if __name__ == "__main__":
    unittest.main()
