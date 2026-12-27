"""Unified JSON-lines subprocess bridge for HUD and Dashboard helpers."""

import json
import logging
import os
import subprocess
import sys
import threading
import time
from typing import Any, Callable

from whisper_typing.logging_setup import start_stderr_pump

LOG = logging.getLogger("whisper-voice-typing")


class SubprocessBridge:
    """Manages a persistent child Python helper communicating via JSON-lines on stdio."""

    def __init__(
        self,
        tag: str,
        module_name: str,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        lazy: bool = False,
        respawn_backoff: float = 3.0,
        extra_env: dict[str, str] | None = None,
    ) -> None:
        self.tag = tag
        self.module_name = module_name
        self.on_event = on_event
        self.respawn_backoff = respawn_backoff
        self.extra_env = extra_env or {}

        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._closed = False
        self._ready = False
        self._last_fail_time = 0.0

        if not lazy:
            self.ensure_started()

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def is_ready(self) -> bool:
        with self._lock:
            return self.is_running() and self._ready

    def ensure_started(self) -> subprocess.Popen[str] | None:
        if self._closed:
            return None
        with self._lock:
            if self.is_running():
                return self._proc
            if self._last_fail_time and (time.monotonic() - self._last_fail_time) < self.respawn_backoff:
                return None

            env = os.environ.copy()
            env.update(self.extra_env)
            env["PYTHONUNBUFFERED"] = "1"
            self._ready = False
            try:
                proc = subprocess.Popen(
                    [sys.executable, "-m", self.module_name],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    bufsize=1,
                    env=env,
                )
            except OSError as exc:
                self._last_fail_time = time.monotonic()
                LOG.exception("[%s] Failed to launch %s: %s", self.tag, self.module_name, exc)
                self._proc = None
                return None

            self._proc = proc
            LOG.info("[%s] Launched %s (pid=%d)", self.tag, self.module_name, proc.pid)
            start_stderr_pump(LOG, proc, self.tag)
            threading.Thread(
                target=self._read_events,
                args=(proc,),
                name=f"{self.tag.lower().replace(' ', '-')}-events",
                daemon=True,
            ).start()
            return proc

    def _read_events(self, proc: subprocess.Popen[str]) -> None:
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    LOG.debug("[%s] Ignoring non-JSON stdout: %s", self.tag, line[:200])
                    continue
                if msg.get("event") == "ready":
                    with self._lock:
                        self._ready = True
                        self._last_fail_time = 0.0
                    LOG.info("[%s] Ready (pid=%d)", self.tag, proc.pid)
                if self.on_event is not None:
                    self.on_event(msg)
        except OSError as exc:
            LOG.warning("[%s] Event reader error: %s", self.tag, exc)

        rc = proc.wait()
        with self._lock:
            if self._proc is proc:
                self._proc = None
                self._ready = False
            if not self._closed:
                if rc != 0:
                    self._last_fail_time = time.monotonic()
                LOG.warning("[%s] Helper exited unexpectedly (pid=%d, rc=%s)", self.tag, proc.pid, rc)

    def send(self, payload: dict[str, Any], ensure_running: bool = False) -> bool:
        proc = self.ensure_started() if ensure_running else self._proc
        if not proc or not proc.stdin:
            return False
        data = json.dumps(payload, ensure_ascii=False) + "\n"
        with self._lock:
            if self._proc is not proc or proc.poll() is not None:
                return False
            try:
                proc.stdin.write(data)
                proc.stdin.flush()
                return True
            except OSError as exc:
                LOG.debug("[%s] stdin write failed: %s", self.tag, exc)
                self._proc = None
                self._ready = False
                return False

    def shutdown(self) -> None:
        self._closed = True
        with self._lock:
            proc = self._proc
            self._proc = None
            self._ready = False
        if proc and proc.poll() is None:
            try:
                if proc.stdin:
                    proc.stdin.write('{"cmd":"quit"}\n')
                    proc.stdin.flush()
                proc.wait(timeout=0.8)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.terminate()
                    proc.wait(timeout=0.8)
                except (OSError, subprocess.TimeoutExpired):
                    try:
                        proc.kill()
                    except OSError:
                        pass
