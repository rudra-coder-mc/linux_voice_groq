"""Microphone recording and FFmpeg speech compression."""

import collections
import logging
import os
import signal
import subprocess
import threading
import time
from pathlib import Path

LOG = logging.getLogger("whisper-voice-typing")


class AudioRecorder:
    """Records 16 kHz mono PCM WAV via ffmpeg/PulseAudio-PipeWire into a private path."""

    def __init__(self, output_path: Path | str) -> None:
        self.output_path = Path(output_path)
        self.process: subprocess.Popen[str] | None = None
        self.is_recording = False
        self.start_time = 0.0
        self._stderr_lines: collections.deque[str] = collections.deque(maxlen=30)

    def _drain_stderr(self, proc: subprocess.Popen[str]) -> None:
        try:
            assert proc.stderr is not None
            for line in proc.stderr:
                line = line.strip()
                if line:
                    self._stderr_lines.append(line)
        except OSError:
            pass

    def start(self) -> bool:
        if self.is_recording:
            return False
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        if self.output_path.exists():
            try:
                self.output_path.unlink()
            except OSError as exc:
                LOG.warning("Failed to remove old recording file %s: %s", self.output_path, exc)

        cmd = [
            "ffmpeg", "-y",
            "-f", "pulse",
            "-i", "default",
            "-ar", "16000",
            "-ac", "1",
            "-c:a", "pcm_s16le",
            str(self.output_path),
        ]
        self._stderr_lines.clear()
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            threading.Thread(
                target=self._drain_stderr,
                args=(proc,),
                name="ffmpeg-rec-stderr",
                daemon=True,
            ).start()
            time.sleep(0.06)
            rc = proc.poll()
            if rc is not None:
                tail = " | ".join(list(self._stderr_lines)[-5:])
                LOG.error("ffmpeg failed to start recording (rc=%s): %s", rc, tail or "no stderr output")
                self.process = None
                self.is_recording = False
                return False
            self.process = proc
            self.is_recording = True
            self.start_time = time.monotonic()
            return True
        except OSError as exc:
            LOG.exception("Failed to start ffmpeg recorder: %s", exc)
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
            proc.send_signal(signal.SIGINT)
            rc = proc.wait(timeout=4)
        except (OSError, subprocess.TimeoutExpired) as exc:
            LOG.warning("ffmpeg did not exit cleanly on SIGINT (%s); killing", exc)
            try:
                proc.kill()
                rc = proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                pass
        duration = time.monotonic() - self.start_time
        size = self.output_path.stat().st_size if self.output_path.exists() else 0
        if size > 1000:
            try:
                os.chmod(self.output_path, 0o600)
            except OSError:
                pass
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
    """Compress raw WAV to 32 kbps MP3 (or 24 kbps Opus) for fast Groq upload."""
    if not audio_path or not os.path.exists(audio_path):
        return audio_path

    ext = os.path.splitext(audio_path)[1].lower()
    if ext in (".mp3", ".ogg", ".opus", ".m4a", ".webm"):
        return audio_path

    base = os.path.splitext(audio_path)[0]
    out_mp3 = f"{base}_compressed.mp3"
    out_ogg = f"{base}_compressed.ogg"

    encoders = [
        (["ffmpeg", "-y", "-i", audio_path, "-c:a", "libmp3lame", "-b:a", "32k", "-ar", "16000", "-ac", "1", out_mp3], out_mp3),
        (["ffmpeg", "-y", "-i", audio_path, "-c:a", "libopus", "-b:a", "24k", "-application", "voip", "-ar", "16000", "-ac", "1", out_ogg], out_ogg),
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
