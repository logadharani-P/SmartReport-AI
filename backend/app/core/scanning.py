"""Optional ClamAV malware scanning for uploaded files.

Scanning is opt-in (CLAMAV_ENABLED=true). When enabled and the ClamAV daemon is
unreachable, uploads are rejected rather than silently bypassing the scanner.
"""
from __future__ import annotations

import socket
import struct
from pathlib import Path

from app.core.config import settings

_CHUNK = 64 * 1024


class MalwareScanError(RuntimeError):
    pass


def scan_file(path: Path) -> None:
    """Scan a file with ClamAV INSTREAM. Raises MalwareScanError when infected
    or when the scanner is unavailable while enabled."""
    if not settings.clamav_enabled:
        return
    try:
        with socket.create_connection((settings.clamav_host, settings.clamav_port), timeout=10) as sock:
            sock.sendall(b"zINSTREAM\x00")
            with path.open("rb") as handle:
                while chunk := handle.read(_CHUNK):
                    sock.sendall(struct.pack("!L", len(chunk)) + chunk)
            sock.sendall(struct.pack("!L", 0))
            response = b""
            while True:
                data = sock.recv(4096)
                if not data:
                    break
                response += data
    except OSError as exc:  # connection refused, timeout, ...
        raise MalwareScanError("Malware scanner is unavailable. Upload was rejected for safety.") from exc

    result = response.decode("utf-8", errors="replace").strip()
    if result.endswith("OK"):
        return
    if "FOUND" in result:
        raise MalwareScanError("The uploaded file was flagged by the malware scanner and was rejected.")
    raise MalwareScanError("Malware scan failed. Upload was rejected for safety.")
