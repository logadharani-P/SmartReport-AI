"""Runtime safety tests for the LibreOffice subprocess wrapper."""
from __future__ import annotations

import os
import sys
import time

import pytest

from app.services.office import OfficeEngineError, _run_process, remove_tree


def _pid_alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_timeout_kills_process_tree_and_does_not_hang(tmp_path):
    child_pid_file = tmp_path / "child.pid"
    parent_code = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open(r'{child_pid_file}', 'w', encoding='utf-8').write(str(child.pid))\n"
        "time.sleep(60)\n"
    )
    started = time.monotonic()
    with pytest.raises(OfficeEngineError, match="timed out"):
        _run_process([sys.executable, "-c", parent_code], timeout=2)
    elapsed = time.monotonic() - started
    assert elapsed < 20, f"timeout handling took too long ({elapsed:.1f}s)"
    assert child_pid_file.is_file(), "test helper child did not start"
    child_pid = int(child_pid_file.read_text(encoding="utf-8").strip())

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and _pid_alive(child_pid):
        time.sleep(0.2)
    assert not _pid_alive(child_pid), "child process survived the timeout"


def test_remove_tree_deletes_read_only_profile_tree(tmp_path):
    """LibreOffice/portable profiles contain read-only files and directories."""
    import stat

    profile = tmp_path / "lo_profile_test"
    nested = profile / "user" / "basic" / "Standard"
    nested.mkdir(parents=True)
    (nested / "script.xlb").write_text("readonly", encoding="utf-8")
    os.chmod(nested / "script.xlb", stat.S_IREAD)
    os.chmod(nested, stat.S_IREAD | stat.S_IEXEC)
    os.chmod(profile / "user" / "basic", stat.S_IREAD | stat.S_IEXEC)
    os.chmod(profile / "user", stat.S_IREAD | stat.S_IEXEC)
    os.chmod(profile, stat.S_IREAD | stat.S_IEXEC)

    remove_tree(profile)

    assert not profile.exists()
