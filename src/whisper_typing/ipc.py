"""Newline-framed UNIX domain socket IPC with timeouts and restrictive permissions."""

import logging
import os
import socket
import threading
from pathlib import Path
from typing import Callable

LOG = logging.getLogger("whisper-voice-typing")

MAX_MESSAGE_BYTES = 1024 * 1024  # 1 MB safety cap


def _read_line(conn: socket.socket, max_bytes: int = MAX_MESSAGE_BYTES) -> str:
    chunks: list[bytes] = []
    total = 0
    while total < max_bytes:
        data = conn.recv(65536)
        if not data:
            break
        nl = data.find(b"\n")
        if nl != -1:
            chunks.append(data[:nl])
            break
        chunks.append(data)
        total += len(data)
    return b"".join(chunks).decode("utf-8", errors="ignore").strip()


class UnixSocketServer:
    """Threaded UNIX domain socket server using newline-delimited messages."""

    def __init__(
        self,
        socket_path: Path | str,
        handler: Callable[[str], str],
        conn_timeout: float = 5.0,
    ) -> None:
        self.socket_path = Path(socket_path)
        self.handler = handler
        self.conn_timeout = conn_timeout
        self._sock: socket.socket | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        if self.socket_path.exists():
            try:
                self.socket_path.unlink()
            except OSError as exc:
                LOG.warning("[IPC] Could not remove stale socket %s: %s", self.socket_path, exc)

        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(self.socket_path))
        os.chmod(self.socket_path, 0o600)
        sock.listen(8)
        sock.settimeout(0.5)
        self._sock = sock

        self._thread = threading.Thread(target=self._accept_loop, name="whisper-ipc", daemon=True)
        self._thread.start()
        LOG.info("[IPC] Listening on %s", self.socket_path)

    def _accept_loop(self) -> None:
        assert self._sock is not None
        while not self._stop_event.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError as exc:
                if not self._stop_event.is_set():
                    LOG.error("[IPC] Accept error: %s", exc)
                break
            threading.Thread(target=self._handle_conn, args=(conn,), daemon=True).start()

    def _handle_conn(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(self.conn_timeout)
            msg = _read_line(conn)
            if not msg:
                return
            reply = self.handler(msg)
            if reply is None:
                reply = "OK"
            if not reply.endswith("\n"):
                reply += "\n"
            conn.sendall(reply.encode("utf-8"))
        except socket.timeout:
            LOG.warning("[IPC] Client connection timed out")
        except OSError as exc:
            LOG.debug("[IPC] Connection error: %s", exc)
        except Exception as exc:
            LOG.exception("[IPC] Unhandled command error: %s", exc)
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def stop(self) -> None:
        self._stop_event.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self.socket_path.exists():
            try:
                self.socket_path.unlink()
            except OSError:
                pass


def send_socket_command(
    socket_path: Path | str,
    cmd: str,
    timeout: float = 2.0,
    return_response: bool = False,
) -> str | bool | None:
    path = Path(socket_path)
    if not path.exists():
        return None if return_response else False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(str(path))
            sock.sendall((cmd.rstrip("\n") + "\n").encode("utf-8"))
            reply = _read_line(sock)
        return reply if return_response else True
    except OSError:
        return None if return_response else False
