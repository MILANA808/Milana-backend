"""Non-browser tests for the local UDP DNS wire fixture."""
import unittest

from tests.fixtures.dns_rebinding_proxy import ScriptedDnsWireServer, WireDnsResolver


class DnsWireProtocolTests(unittest.TestCase):
    def test_udp_a_and_aaaa_queries_return_successive_complete_answer_sets(self):
        hostname = "wire.aksi.test"
        with ScriptedDnsWireServer(
            {hostname: [(["127.0.0.1"], []), (["10.0.0.7"], ["fd00::7"])]}
        ) as server:
            resolver = WireDnsResolver(server.address)
            first = resolver.resolve_all(hostname)
            second = resolver.resolve_all(hostname)

            self.assertEqual(first, ("127.0.0.1",))
            self.assertEqual(second, ("10.0.0.7", "fd00::7"))
            self.assertEqual(
                server.queries,
                [
                    (hostname, 1),
                    (hostname, 28),
                    (hostname, 1),
                    (hostname, 28),
                ],
            )


if __name__ == "__main__":
    unittest.main()
