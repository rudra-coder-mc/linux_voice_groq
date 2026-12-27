"""Unit tests for live recording command construction and PCM RMS level calculation."""

import math
import struct
import unittest
from pathlib import Path

from whisper_typing.recorder import (
    build_ffmpeg_command,
    choose_live_format,
    compute_pcm_level,
)


class TestRecorder(unittest.TestCase):
    def test_compute_pcm_level_silence_and_tone(self):
        silence = struct.pack("<200h", *([0] * 200))
        self.assertEqual(compute_pcm_level(silence), 0.0)
        self.assertEqual(compute_pcm_level(b"\x00\x00" * 4), 0.0)

        tone_samples = [int(10000 * math.sin(2 * math.pi * 440 * i / 16000)) for i in range(640)]
        tone = struct.pack(f"<{len(tone_samples)}h", *tone_samples)
        level = compute_pcm_level(tone)
        self.assertGreater(level, 0.5)
        self.assertLessEqual(level, 1.0)

    def test_choose_live_format_uncompressed_vs_compressed(self):
        ext_raw, args_raw = choose_live_format(compress=False)
        self.assertEqual(ext_raw, ".wav")
        self.assertIn("pcm_s16le", args_raw)

        ext_comp, args_comp = choose_live_format(compress=True)
        self.assertIn(ext_comp, (".ogg", ".mp3", ".wav"))
        self.assertIn("-ar", args_comp)

    def test_build_ffmpeg_command_dual_output(self):
        cmd = build_ffmpeg_command(Path("/run/user/1000/test.ogg"), ["-c:a", "libopus", "-b:a", "24k"])
        self.assertEqual(cmd.count("-map"), 2)
        self.assertIn("/run/user/1000/test.ogg", cmd)
        self.assertEqual(cmd[-3:], ["-f", "s16le", "pipe:1"])


if __name__ == "__main__":
    unittest.main()
