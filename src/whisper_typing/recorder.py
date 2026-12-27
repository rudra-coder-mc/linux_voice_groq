"""Microphone recording with live Opus/MP3 encoding and in-memory PCM waveform levels."""

import collections
import logging
import math
import os
import signal
import struct
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

LOG = logging.getLogger("whisper-voice-typing")

SAMPLE_RATE = 16000
CHANNELS = 1
PCM_CHUNK_BYTES = 1280  # 40 ms @ 16 kHz mono s16le (~25 Hz HUD waveform updates)

_ENCODER_CACHE: dict[str, bool] = {}


def _has_ffmpeg_encoder(encoder: str) -> bool:
    if encoder in _ENCODER_CACHE:
        return _ENCODER_CACHE[encoder]
    try:
        res = subprocess.run(
            ["ffmpeg", "-hide_banner", "-encoders"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
        )
        available = f" {encoder} " in res.stdout
    except (OSError, subprocess.SubprocessError):
        available = False
    _ENCODER_CACHE[encoder] = available
    return available


def compute_pcm_level(pcm_bytes: bytes) -> float:
    """Compute perceptual RMS mic level in [0.0, 1.0] from 16-bit signed LE PCM bytes."""
    usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
    n_samples = usable // 2
    if n_samples < 16:
        return 0.0
    samples = struct.unpack_from(f"<{n_samples}h", pcm_bytes, 0)
    sq_sum = sum(s * s for s in samples)
    rms = math.sqrt(sq_sum / n_samples) / 32768.0
    level = (rms / 0.14) ** 0.62
    return 0.0 if level < 0.0 else (1.0 if level > 1.0 else level)


def choose_live_format(compress: bool = True) -> tuple[str, list[str]]:
    """Select the best live recording container extension and ffmpeg encoder flags."""
    if not compress:
        return ".wav", ["-c:a", "pcm_s16le", "-ar", str(SAMPLE_RATE), "-ac", str(CHANNELS)]
    if _has_ffmpeg_encoder("libopus"):
        return ".ogg", [
            "-c:a", "libopus",
            "-b:a", "24k",
            "-application", "voip",
            "-ar", str(SAMPLE_RATE),
            "-ac", str(CHANNELS),
        ]
    if _has_ffmpeg_encoder("libmp3lame"):
        return ".mp3", [
            "-c:a", "libmp3lame",
            "-b:a", "32k",
            "-ar", str(SAMPLE_RATE),
            "-ac", str(CHANNELS),
        ]
    LOG.warning("No live Opus/MP3 encoder found in ffmpeg; falling back to WAV")
    return ".wav", ["-c:a", "pcm_s16le", "-ar", str(SAMPLE_RATE), "-ac", str(CHANNELS)]


def build_ffmpeg_command(output_path: Path | str, codec_args: list[str]) -> list[str]:
    """Build single-process dual-output ffmpeg command (compressed file + PCM stdout pipe)."""
    return [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "warning",
        "-f", "pulse",
        "-i", "default",
        "-map", "0:a", *codec_args, str(output_path),
        "-map", "0:a",
        "-c:a", "pcm_s16le",
        "-ar", str(SAMPLE_RATE),
        "-ac", str(CHANNELS),
        "-f", "s16le",
        "pipe:1",
    ]


class AudioRecorder:
    """
    Captures microphone audio via a single ffmpeg process:
      - Output 1 writes upload-ready Ogg/Opus (or MP3/WAV fallback) straight to disk.
      - Output 2 streams raw s16le PCM to stdout for real-time RMS HUD level updates.
    """

    def __init__(
        self,
        output_path: Path | str,
        on_level: Callable[[float], None] | None = None,
    ) -> None:
        self.base_path = Path(output_path).with_suffix("")
        self.output_path = Path(output_path)
        self.on_level = on_level
        self.process: subprocess.Popen[bytes] | None = None
        self.is_recording = False
        self.start_time = 0.0
        self._stderr_lines: collections.deque[str] = collections.deque(maxlen=30)

    def _drain_stderr(self, proc: subprocess.Popen[bytes]) -> None:
        try:
            assert proc.stderr is not None
            for raw in proc.stderr:
                line = raw.decode("utf-8", errors="replace").strip()
                if line:
                    self._stderr_lines.append(line)
        except OSError:
            pass

    def _drain_pcm(self, proc: subprocess.Popen[bytes]) -> None:
        try:
            assert proc.stdout is not None
            remainder = b""
            while True:
                chunk = proc.stdout.read(PCM_CHUNK_BYTES)
                if not chunk:
                    break
                buf = remainder + chunk
                if len(buf) < PCM_CHUNK_BYTES:
                    remainder = buf
                    continue
                usable = len(buf) - (len(buf) % 2)
                sample_slice = buf[:usable]
                remainder = buf[usable:]
                if self.on_level is not None and self.is_recording:
                    self.on_level(compute_pcm_level(sample_slice))
        except OSError:
            pass

    def _cleanup_stale_files(self) -> None:
        for ext in (".ogg", ".mp3", ".wav"):
            candidate = self.base_path.with_suffix(ext)
            if candidate.exists():
                try:
                    candidate.unlink()
                except OSError as exc:
                    LOG.warning("Failed to remove old recording file %s: %s", candidate, exc)

    def start(self, compress: bool = True) -> bool:
        if self.is_recording:
            return False
        self.base_path.parent.mkdir(parents=True, exist_ok=True)
        self._cleanup_stale_files()

        ext, codec_args = choose_live_format(compress=compress)
        self.output_path = self.base_path.with_suffix(ext)
        cmd = build_ffmpeg_command(self.output_path, codec_args)

        self._stderr_lines.clear()
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self.process = proc
            self.is_recording = True
            self.start_time = time.monotonic()

            threading.Thread(target=self._drain_stderr, args=(proc,), name="ffmpeg-rec-stderr", daemon=True).start()
            threading.Thread(target=self._drain_pcm, args=(proc,), name="ffmpeg-rec-pcm", daemon=True).start()

            time.sleep(0.08)
            rc = proc.poll()
            if rc is not None:
                tail = " | ".join(list(self._stderr_lines)[-5:])
                LOG.error("ffmpeg failed to start recording (rc=%s): %s", rc, tail or "no stderr output")
                self.process = None
                self.is_recording = False
                return False
            LOG.info("[Recorder] Live recording started -> %s", self.output_path.name)
            return True
        except OSError as exc:
            LOG.exception("Failed to start ffmpeg recorder: %s", exc)
            self.process = None
            self.is_recording = False
            return False

    def stop(self) -> tuple[str | None, float]:
        if not self.is_recording or not self.process:
            return None, 0.0
        proc = self.process
        self.process = None
        self.is_recording = False
        rc = None
        try:
            # Prefer 'q\n' on stdin so ffmpeg flushes trailing Opus/MP3 frames cleanly.
            if proc.stdin is not None:
                try:
                    proc.stdin.write(b"q\n")
                    proc.stdin.flush()
                    proc.stdin.close()
                except OSError:
                    proc.send_signal(signal.SIGINT)
            else:
                proc.send_signal(signal.SIGINT)
            rc = proc.wait(timeout=4)
        except (OSError, subprocess.TimeoutExpired) as exc:
            LOG.warning("ffmpeg did not exit cleanly (%s); killing", exc)
            try:
                proc.kill()
                rc = proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                pass
        duration = time.monotonic() - self.start_time
        size = self.output_path.stat().st_size if self.output_path.exists() else 0
        min_bytes = 250 if self.output_path.suffix in (".ogg", ".mp3", ".opus") else 1000
        if size > min_bytes:
            try:
                os.chmod(self.output_path, 0o600)
            except OSError:
                pass
            LOG.info("[Recorder] Stopped %s (%.2fs, %.1f KB)", self.output_path.name, duration, size / 1024)
            return str(self.output_path), duration
        tail = " | ".join(list(self._stderr_lines)[-5:])
        LOG.warning(
            "Recording stopped without usable audio (duration=%.2fs, size=%dB, rc=%s): %s",
            duration,
            size,
            rc,
            tail or "no stderr",
        )
        return None, duration


def compress_audio(audio_path: str) -> str:
    """Fallback compression helper when given an uncompressed WAV file directly."""
    if not audio_path or not os.path.exists(audio_path):
        return audio_path

    ext = os.path.splitext(audio_path)[1].lower()
    if ext in (".mp3", ".ogg", ".opus", ".m4a", ".webm"):
        return audio_path

    base = os.path.splitext(audio_path)[0]
    out_ogg = f"{base}_compressed.ogg"
    out_mp3 = f"{base}_compressed.mp3"

    encoders = [
        (["ffmpeg", "-y", "-i", audio_path, "-c:a", "libopus", "-b:a", "24k", "-application", "voip", "-ar", "16000", "-ac", "1", out_ogg], out_ogg),
        (["ffmpeg", "-y", "-i", audio_path, "-c:a", "libmp3lame", "-b:a", "32k", "-ar", "16000", "-ac", "1", out_mp3], out_mp3),
    ]

    for cmd, out_file in encoders:
        try:
            if os.path.exists(out_file):
                os.remove(out_file)
            t0 = time.monotonic()
            res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=5)
            if res.returncode == 0 and os.path.exists(out_file) and os.path.getsize(out_file) > 200:
                os.chmod(out_file, 0o600)
                orig_sz = os.path.getsize(audio_path)
                comp_sz = os.path.getsize(out_file)
                dt = (time.monotonic() - t0) * 1000
                ratio = (orig_sz / comp_sz) if comp_sz > 0 else 1.0
                LOG.info(
                    "[FFmpeg Compression] %.1f KB -> %.1f KB (%.1fx smaller) in %.0fms",
                    orig_sz / 1024,
                    comp_sz / 1024,
                    ratio,
                    dt,
                )
                return out_file
            err_tail = (res.stderr or "").strip().splitlines()[-3:]
            LOG.warning("[FFmpeg Compression] %s failed (rc=%s): %s", cmd[4], res.returncode, " | ".join(err_tail) or "no stderr")
        except (OSError, subprocess.SubprocessError) as exc:
            LOG.warning("[FFmpeg Compression] Encoder error: %s", exc)

    LOG.warning("[FFmpeg Compression] Compression failed, falling back to original audio.")
    return audio_path
