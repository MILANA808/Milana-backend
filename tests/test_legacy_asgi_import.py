"""Compatibility test for legacy Render services using the app:app ASGI target."""
import subprocess
import sys
import unittest


class LegacyAsgiImportTests(unittest.TestCase):
    def test_app_package_exports_the_canonical_fastapi_application(self):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "from app import app; import main; "
                "assert app is main.app; "
                "assert app.title == 'Milana-backend (AKSI)'",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
