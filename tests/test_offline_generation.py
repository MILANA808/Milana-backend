"""The default AKSI chat mode must not invoke paid or remote model providers."""
import os
import unittest
from unittest.mock import AsyncMock, patch

from app.core import llm


class OfflineGenerationTests(unittest.IsolatedAsyncioTestCase):
    async def test_default_mode_is_offline_and_disables_all_model_calls(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AKSI_GENERATION_MODE", None)
            with patch.object(llm, "_chat_openai_compatible", new=AsyncMock()) as paid, \
                 patch.object(llm, "_ollama", new=AsyncMock()) as local, \
                 patch.object(llm.knowledge, "lookup", return_value=None), \
                 patch.object(llm.memory, "context_text", return_value=""), \
                 patch.object(llm.memory, "history", return_value=[]), \
                 patch.object(llm.memory, "append"):
                chunks = [part async for part in llm.generate("Объясни неизвестный запрос")]
        self.assertIn("режиме «offline»", "".join(chunks))
        paid.assert_not_awaited()
        local.assert_not_awaited()

    def test_unknown_mode_fails_closed_to_offline(self):
        with patch.dict(os.environ, {"AKSI_GENERATION_MODE": "surprise"}):
            self.assertEqual(llm.generation_status()["mode"], "offline")
            self.assertFalse(llm.generation_status()["paid_api_providers_enabled"])

    def test_ollama_mode_does_not_enable_paid_providers(self):
        with patch.dict(os.environ, {"AKSI_GENERATION_MODE": "ollama"}):
            status = llm.generation_status()
        self.assertTrue(status["local_ollama_enabled"])
        self.assertFalse(status["paid_api_providers_enabled"])


if __name__ == "__main__":
    unittest.main()
