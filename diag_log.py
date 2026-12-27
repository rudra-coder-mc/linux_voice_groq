"""
Lightweight bounded rotating diagnostic logger for desktop daemon & helper apps.

Writes structured timestamped logs to a rotating file (default 5 MB x 3 backups)
and mirrors warnings/errors/events to stderr so both the log file and systemd's
journald capture what failed, why it failed, and full tracebacks.
"""

import logging
from logging.handlers import RotatingFileHandler
import os
import sys
import threading

DEFAULT_MAX_BYTES = 5 * 1024 * 1024  # 5 MB per file
DEFAULT_BACKUP_COUNT = 3             # ~20 MB max total disk usage


def setup_logger(name, log_dir, filename, max_bytes=DEFAULT_MAX_BYTES, backup_count=DEFAULT_BACKUP_COUNT):
    """Create or return a rotating file + stderr logger and return (logger, log_path)."""
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, filename)

    logger = logging.getLogger(name)
    if getattr(logger, "_diag_configured", False):
        return logger, log_path

    logger.setLevel(logging.INFO)
    logger.propagate = False

    formatter = logging.Formatter(
        fmt="%(asctime)s.%(msecs)03d [%(levelname)s] [pid=%(process)d] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    try:
        file_handler = RotatingFileHandler(
            log_path,
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except OSError as exc:
        print(f"[{name}] Failed to open log file {log_path}: {exc}", file=sys.stderr, flush=True)

    stream_handler = logging.StreamHandler(sys.stderr)
    stream_handler.setLevel(logging.INFO)
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    logger._diag_configured = True
    return logger, log_path


def install_exception_hooks(logger):
    """Log uncaught exceptions from both main thread and background threads."""
    prev_sys_hook = sys.excepthook

    def _sys_hook(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            prev_sys_hook(exc_type, exc_value, exc_tb)
            return
        logger.critical("Uncaught exception in main thread", exc_info=(exc_type, exc_value, exc_tb))
        prev_sys_hook(exc_type, exc_value, exc_tb)

    sys.excepthook = _sys_hook

    if hasattr(threading, "excepthook"):
        prev_thread_hook = threading.excepthook

        def _thread_hook(args):
            if issubclass(args.exc_type, SystemExit):
                return
            thread_name = args.thread.name if args.thread else "unknown"
            logger.critical(
                "Uncaught exception in thread '%s'",
                thread_name,
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
            )
            prev_thread_hook(args)

        threading.excepthook = _thread_hook


def log_startup(logger, label, log_path=None):
    """Log process and display session environment for post-mortem debugging."""
    env_keys = (
        "DISPLAY",
        "WAYLAND_DISPLAY",
        "XDG_SESSION_TYPE",
        "XDG_CURRENT_DESKTOP",
        "XDG_RUNTIME_DIR",
        "DBUS_SESSION_BUS_ADDRESS",
    )
    env_summary = " ".join(f"{k}={os.environ.get(k) or '<unset>'}" for k in env_keys)
    py_ver = sys.version.split()[0]
    logger.info(
        "%s starting: python=%s argv=%s log=%s env={%s}",
        label,
        py_ver,
        sys.argv,
        log_path or "<stderr-only>",
        env_summary,
    )


def start_stderr_pump(logger, proc, tag):
    """Read a subprocess stderr pipe in a daemon thread and record every line."""
    if proc is None or proc.stderr is None:
        return None

    def _pump():
        try:
            for line in proc.stderr:
                line = line.rstrip()
                if line:
                    logger.warning("[%s stderr] %s", tag, line)
        except Exception as exc:
            logger.warning("[%s] stderr reader stopped: %s", tag, exc)

    t = threading.Thread(target=_pump, name=f"{tag}-stderr", daemon=True)
    t.start()
    return t
