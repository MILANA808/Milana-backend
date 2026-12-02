"""Public chat API must create unique private memory sessions when omitted."""
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
import main


async def fake_stream(message, mode, history, memory, session_id):
    yield "test response"


class ChatSessionIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)

    def test_chat_without_session_id_gets_unique_session_each_time(self):
        with patch("app.api.chat._stream_chunks", fake_stream):
            first = self.client.post("/api/chat", json={"message": "hello"})
            second = self.client.post("/api/chat", json={"message": "hello"})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        one = first.json()["session_id"]
        two = second.json()["session_id"]
        self.assertRegex(one, r"^[0-9a-f]{32}$")
        self.assertRegex(two, r"^[0-9a-f]{32}$")
        self.assertNotEqual(one, two)

    def test_stream_without_session_id_returns_generated_private_session(self):
        with patch("app.api.chat._stream_chunks", fake_stream):
            response = self.client.post("/api/chat/stream", json={"message": "hello"})
        self.assertEqual(response.status_code, 200)
        self.assertIn('"session_id":', response.text)
        self.assertIn("\n\n", response.text)
        self.assertNotIn("\\n\\n", response.text)
        self.assertNotIn('"session_id": "default"', response.text)


if __name__ == "__main__":
    unittest.main()
