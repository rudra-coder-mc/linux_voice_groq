"""Unit tests for config schema validation and 0o600 atomic persistence."""

import os
import stat
import tempfile
import unittest
from pathlib import Path

from whisper_typing.config import load_config, save_config, validate_config


class TestConfig(unittest.TestCase):
    def test_validate_drops_unknown_keys_and_normalizes_style(self):
        cfg = validate_config({
            "groq_api_key": "  gsk_test123  ",
            "polish_style": "invalid_style",
            "language": " EN ",
            "unexpected": "drop_me",
        })
        self.assertEqual(cfg["groq_api_key"], "gsk_test123")
        self.assertEqual(cfg["polish_style"], "clean")
        self.assertEqual(cfg["language"], "en")
        self.assertNotIn("unexpected", cfg)

    def test_save_config_sets_0600_and_tightens_legacy_perms(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            self.assertTrue(save_config({"groq_api_key": "gsk_secret"}, config_file=cfg_path))
            self.assertEqual(stat.S_IMODE(os.stat(cfg_path).st_mode), 0o600)

            os.chmod(cfg_path, 0o644)
            loaded = load_config(config_file=cfg_path)
            self.assertEqual(loaded["groq_api_key"], "gsk_secret")
            self.assertEqual(stat.S_IMODE(os.stat(cfg_path).st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
