"""Unit tests for framed UNIX socket IPC and permissions."""

import os
import stat
import tempfile
import unittest
from pathlib import Path

from whisper_typing.ipc import UnixSocketServer, send_socket_command


class TestIPC(unittest.TestCase):
    def test_roundtrip_and_socket_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            sock_path = Path(tmp) / "daemon.sock"
            server = UnixSocketServer(sock_path, lambda msg: "PONG" if msg == "PING" else "OK")
            server.start()
            try:
                mode = stat.S_IMODE(os.stat(sock_path).st_mode)
                self.assertEqual(mode, 0o600)
                self.assertEqual(send_socket_command(sock_path, "PING", return_response=True), "PONG")
                self.assertTrue(send_socket_command(sock_path, "TOGGLE"))
            finally:
                server.stop()
            self.assertFalse(sock_path.exists())


if __name__ == "__main__":
    unittest.main()
