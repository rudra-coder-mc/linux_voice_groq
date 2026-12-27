"""Unit tests for AI polish prompt construction and output cleanup."""

import unittest

from whisper_typing.groq_client import build_polish_system_prompt, clean_polished_output


class TestPolish(unittest.TestCase):
    def test_clean_polished_output_strips_think_and_wrapper_tags(self):
        raw = "<think>reasoning here</think>\n<transcript>Hello\u00a0world\u2011wide.</transcript>"
        self.assertEqual(clean_polished_output(raw), "Hello world-wide.")

    def test_build_polish_prompt_includes_vocab_and_injection_guard(self):
        prompt = build_polish_system_prompt(
            style="format",
            custom_vocab="Wayland, KRunner",
            extra_instructions="Prefer concise bullets.",
        )
        self.assertIn("<transcript>", prompt)
        self.assertIn("Wayland, KRunner", prompt)
        self.assertIn("Prefer concise bullets.", prompt)
        self.assertIn("short paragraphs", prompt)


if __name__ == "__main__":
    unittest.main()
