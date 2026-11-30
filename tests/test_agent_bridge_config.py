"""Static contract for the browser-safe agent bridge endpoint."""
from pathlib import Path
import unittest


class AgentBridgeConfigTests(unittest.TestCase):
    def test_agent_bridge_uses_the_live_render_backend(self):
        source = Path("agent.js").read_text(encoding="utf-8")
        self.assertIn("https://aksi-backend-4v6n.onrender.com", source)
        self.assertNotIn("milana-backend.replit.app", source)


if __name__ == "__main__":
    unittest.main()
