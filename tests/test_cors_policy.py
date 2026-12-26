"""CORS policy regression tests for the AKSI browser clients."""
import unittest
from fastapi.testclient import TestClient
import main


class CorsPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)

    def test_trusted_frontend_preflight_is_limited_to_explicit_methods_and_headers(self):
        response = self.client.options(
            "/api/login",
            headers={
                "Origin": "https://milana808.github.io",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.headers.get("access-control-allow-origin"),
            "https://milana808.github.io",
        )
        methods = response.headers.get("access-control-allow-methods", "")
        self.assertNotIn("*", methods)
        self.assertIn("POST", methods)

        allowed_headers = response.headers.get("access-control-allow-headers", "").lower()
        self.assertIn("authorization", allowed_headers)
        self.assertIn("content-type", allowed_headers)
        self.assertIn("x-admin-token", allowed_headers)

    def test_untrusted_origin_does_not_receive_cors_permission(self):
        response = self.client.options(
            "/api/login",
            headers={
                "Origin": "https://attacker.invalid",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIsNone(response.headers.get("access-control-allow-origin"))

    def test_unlisted_request_header_is_rejected(self):
        response = self.client.options(
            "/api/login",
            headers={
                "Origin": "https://milana808.github.io",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "x-unlisted-browser-header",
            },
        )
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
