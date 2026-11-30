"""The public identity DID must come from the active Ed25519 public key."""
import unittest

from app.core.crypto import get_crypto
from app.core.resonance import get_did, identity_block


class ResonanceIdentityTests(unittest.TestCase):
    def test_identity_block_uses_active_ed25519_did(self):
        actual = get_crypto().get_did()
        self.assertEqual(get_did(), actual)
        self.assertEqual(identity_block().get("did"), actual)
        self.assertNotEqual(actual, "did:aksi:ed25519:sovereign-2026")


if __name__ == "__main__":
    unittest.main()
