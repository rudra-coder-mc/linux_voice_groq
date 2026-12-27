"""Argument-parsed CLI entrypoint for Whisper Voice Typing daemon and IPC controls."""

import argparse
import os
import subprocess
import sys

from whisper_typing.config import get_socket_path
from whisper_typing.ipc import send_socket_command


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="whisper-voice-typing",
        description="Groq Whisper voice-to-text dictation daemon and CLI controller.",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--daemon", "--minimized", dest="daemon", action="store_true", help="Run background daemon minimized to tray.")
    group.add_argument("--toggle", action="store_true", help="Toggle voice recording (starts daemon if not running).")
    group.add_argument("--show", action="store_true", help="Show the Voice Typing notepad window.")
    group.add_argument("--settings", action="store_true", help="Open the Settings page.")
    group.add_argument("--status", action="store_true", help="Print daemon state.")
    parser.add_argument("--auto-record", action="store_true", help="Begin recording immediately after daemon startup.")
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    sock = get_socket_path()

    if args.toggle:
        if send_socket_command(sock, "TOGGLE"):
            sys.exit(0)
        env = os.environ.copy()
        subprocess.Popen(
            [sys.executable, "-m", "whisper_typing", "--daemon", "--auto-record"],
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        sys.exit(0)

    if args.show:
        if send_socket_command(sock, "SHOW"):
            sys.exit(0)
        print("Whisper Voice Typing daemon is not running.", file=sys.stderr, flush=True)
        sys.exit(1)

    if args.settings:
        if send_socket_command(sock, "SETTINGS"):
            sys.exit(0)
        print("Whisper Voice Typing daemon is not running.", file=sys.stderr, flush=True)
        sys.exit(1)

    if args.status:
        resp = send_socket_command(sock, "STATUS", return_response=True)
        if resp is not None:
            print(resp, flush=True)
            sys.exit(0)
        print("Whisper Voice Typing daemon is not running.", file=sys.stderr, flush=True)
        sys.exit(1)

    if send_socket_command(sock, "PING"):
        if args.daemon:
            sys.exit(0)
        send_socket_command(sock, "SHOW")
        sys.exit(0)

    from whisper_typing.daemon import run_daemon

    run_daemon(start_minimized=args.daemon, auto_record=args.auto_record)
