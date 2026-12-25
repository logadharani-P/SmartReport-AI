"""LibreOffice headless conversion wrapper with isolated per-run profiles.

Each conversion runs with its own throwaway LibreOffice user profile copied
from a small pre-warmed template. The template is built once from a generated
sample document (never user data), which removes the expensive first-start
profile initialisation from every subsequent conversion while keeping jobs
fully isolated from one another.
"""
from __future__ import annotations

import logging
import os
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from app.core.config import PROJECT_ROOT, settings

logger = logging.getLogger("smartreport.office")

_TEMPLATE_DIR_NAME = "lo_warm_profile"
_TEMPLATE_MARKER = ".smartreport-ready"
_TEMPLATE_LOCK = threading.Lock()
_PROFILE_IGNORE = shutil.ignore_patterns(".lock", "*.lock", ".~lock*", "*.tmp")


class OfficeEngineError(RuntimeError):
    """Raised when LibreOffice is unavailable or fails to convert a file."""


def _candidate_paths() -> list[Path]:
    candidates: list[Path] = []
    if settings.libreoffice_path:
        candidates.append(Path(settings.libreoffice_path))
    which = shutil.which("soffice") or shutil.which("libreoffice")
    if which:
        candidates.append(Path(which))
    # Common Windows install locations (including per-user portable extraction).
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        base = Path(local_app_data) / "Programs"
        candidates.extend(
            [
                base / "LibreOffice" / "program" / "soffice.exe",
                base / "LibreOffice2" / "program" / "soffice.exe",
                base / "LibreOffice" / "program" / "soffice.com",
                base / "LibreOffice2" / "program" / "soffice.com",
            ]
        )
        # Administrative MSI extractions can nest the install under PFiles64.
        for root_name in ("LibreOffice", "LibreOffice2"):
            root = base / root_name
            if root.is_dir():
                candidates.extend(sorted(root.glob("**/program/soffice.exe"))[:3])
                candidates.extend(sorted(root.glob("**/program/soffice.com"))[:3])
    candidates.extend(
        [
            Path(r"C:\Program Files\LibreOffice\program\soffice.exe"),
            Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"),
            PROJECT_ROOT / "tools" / "libreoffice" / "program" / "soffice.exe",
            Path("/usr/bin/soffice"),
            Path("/usr/bin/libreoffice"),
            Path("/usr/local/bin/soffice"),
            Path("/opt/libreoffice/program/soffice"),
            Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"),
        ]
    )
    return candidates


def get_libreoffice_path() -> str | None:
    for candidate in _candidate_paths():
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    return None


def libreoffice_available() -> bool:
    return get_libreoffice_path() is not None


# --------------------------------------------------------------------------- process helpers


def _clear_readonly(path: Path) -> None:
    try:
        os.chmod(path, path.stat().st_mode | stat.S_IWRITE)
    except OSError:
        pass


def _make_tree_writable(path: Path) -> None:
    """Clear read-only modes (bottom-up) from a directory tree."""
    for root, dirs, files in os.walk(path, topdown=False, onerror=lambda *_: None):
        for name in files:
            _clear_readonly(Path(root) / name)
        for name in dirs:
            _clear_readonly(Path(root) / name)
    _clear_readonly(path)


def remove_tree(path: Path) -> None:
    """Remove a temporary directory, retrying briefly while handles are released.

    LibreOffice profiles can contain read-only files and directories (for
    example when the warm profile was seeded from a read-only extraction).
    Windows refuses to delete those until the read-only attribute is cleared,
    which plain ``shutil.rmtree`` does not do.
    """
    for attempt in range(12):
        try:
            is_dir = path.is_dir() and not path.is_symlink()
        except OSError:
            is_dir = False
        if not is_dir:
            _clear_readonly(path)
            try:
                path.unlink()
            except OSError:
                pass
        else:
            _make_tree_writable(path)
            shutil.rmtree(path, ignore_errors=True)
        try:
            exists = path.exists() or path.is_symlink()
        except OSError:
            exists = False
        if not exists:
            return
        time.sleep(0.1 * (attempt + 1))


def _terminate_process_tree(proc: subprocess.Popen) -> None:
    """Force-stop a LibreOffice process and every child it spawned."""
    if proc.poll() is None:
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    capture_output=True,
                    timeout=15,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except Exception:
                logger.warning("taskkill failed for LibreOffice PID %s", proc.pid)
        else:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                pass
    if proc.poll() is None:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        proc.wait(timeout=10)
    except Exception:
        pass


def _run_process(command: list[str], timeout: int) -> tuple[int, str, str]:
    """Run *command* with captured output and kill the whole tree on timeout."""
    popen_kwargs: dict = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "errors": "replace",
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        popen_kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(command, **popen_kwargs)
    except OSError as exc:
        raise OfficeEngineError("The LibreOffice engine could not be started on the server.") from exc
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        _terminate_process_tree(proc)
        try:
            stdout, stderr = proc.communicate(timeout=5)
        except Exception:
            stdout, stderr = "", ""
        raise OfficeEngineError(
            "LibreOffice timed out while converting this file. The document may be too complex or corrupted."
        ) from exc
    return int(proc.returncode or 0), stdout or "", stderr or ""


def _lo_command(
    soffice: str, profile_dir: Path, target_ext: str, outdir: Path, src: Path
) -> list[str]:
    return [
        soffice,
        "--headless",
        "--norestore",
        "--invisible",
        "--nodefault",
        "--nolockcheck",
        f"-env:UserInstallation={profile_dir.as_uri()}",
        "--convert-to",
        target_ext,
        "--outdir",
        str(outdir),
        str(src),
    ]


# --------------------------------------------------------------------------- warm profile template


def _template_path() -> Path:
    return settings.temporary_path / _TEMPLATE_DIR_NAME


def _template_ready(template: Path) -> bool:
    return template.is_dir() and (template / _TEMPLATE_MARKER).is_file()


def _build_warm_template(soffice: str) -> Path | None:
    """Initialise a clean LibreOffice profile once with an app-generated sample.

    The sample never contains user data. The finished profile is moved into
    place atomically and is only ever copied, never used directly, so
    concurrent conversions cannot share a locked profile.
    """
    template = _template_path()
    if _template_ready(template):
        return template
    build_profile: Path | None = None
    sample_dir: Path | None = None
    output_dir: Path | None = None
    try:
        from docx import Document

        settings.temporary_path.mkdir(parents=True, exist_ok=True)
        build_profile = Path(tempfile.mkdtemp(prefix="lo_tpl_profile_", dir=str(settings.temporary_path)))
        sample_dir = Path(tempfile.mkdtemp(prefix="lo_tpl_doc_", dir=str(settings.temporary_path)))
        output_dir = Path(tempfile.mkdtemp(prefix="lo_tpl_out_", dir=str(settings.temporary_path)))
        sample = sample_dir / "warmup.docx"
        document = Document()
        document.add_paragraph("LibreOffice profile warm-up document.")
        document.save(str(sample))
        command = _lo_command(soffice, build_profile, "pdf", output_dir, sample)
        rc, _stdout, stderr = _run_process(command, timeout=settings.libreoffice_timeout_seconds)
        produced = output_dir / "warmup.pdf"
        if rc != 0 or not produced.is_file() or produced.stat().st_size == 0:
            logger.warning(
                "Could not warm the LibreOffice profile (rc=%s, stderr=%s)",
                rc,
                (stderr or "").strip()[:500],
            )
            return None
        (build_profile / _TEMPLATE_MARKER).write_text("ready\n", encoding="ascii")
        if template.exists():
            remove_tree(template)
        try:
            build_profile.rename(template)
        except OSError:
            # Another process may have completed the same cache concurrently.
            if not _template_ready(template):
                return None
        return template if _template_ready(template) else None
    except Exception as exc:
        logger.warning("LibreOffice warm profile setup failed: %s", exc)
        return None
    finally:
        for leftover in (build_profile, sample_dir, output_dir):
            if leftover is not None:
                remove_tree(leftover)


def _prepare_profile_dir(soffice: str) -> Path:
    """Return a fresh isolated profile, seeded from the warm template when available."""
    settings.temporary_path.mkdir(parents=True, exist_ok=True)
    with _TEMPLATE_LOCK:
        template = _template_path()
        if not _template_ready(template):
            _build_warm_template(soffice)
        profile_dir = Path(tempfile.mkdtemp(prefix="lo_profile_", dir=str(settings.temporary_path)))
        if _template_ready(template):
            try:
                shutil.copytree(template, profile_dir, dirs_exist_ok=True, ignore=_PROFILE_IGNORE)
            except Exception as exc:
                logger.warning("Could not seed LibreOffice profile from template: %s", exc)
                remove_tree(profile_dir)
                profile_dir.mkdir(parents=True, exist_ok=True)
        return profile_dir


# --------------------------------------------------------------------------- conversion


def lo_convert(src: Path, target_ext: str, outdir: Path, timeout: int | None = None) -> Path:
    """Convert *src* to *target_ext* into *outdir* using headless LibreOffice.

    Each invocation uses a throwaway user profile so concurrent conversions do
    not block each other and no user configuration is touched.
    """
    soffice = get_libreoffice_path()
    if not soffice:
        raise OfficeEngineError(
            "The LibreOffice conversion engine is not installed or not configured on the server."
        )
    if not src.exists():
        raise OfficeEngineError("The source file for conversion is missing.")
    outdir.mkdir(parents=True, exist_ok=True)
    target_ext = target_ext.lower().lstrip(".")
    expected = outdir / f"{src.stem}.{target_ext}"
    profile_dir = _prepare_profile_dir(soffice)
    command = _lo_command(soffice, profile_dir, target_ext, outdir, src)
    try:
        rc, _stdout, stderr = _run_process(command, timeout=timeout or settings.libreoffice_timeout_seconds)
    finally:
        remove_tree(profile_dir)

    if rc != 0 or not expected.is_file() or expected.stat().st_size == 0:
        logger.warning(
            "LibreOffice conversion failed (rc=%s, target=%s, stderr=%s)",
            rc,
            target_ext,
            (stderr or "").strip()[:800],
        )
        # Some conversions produce a differently-cased extension; look for it.
        if outdir.is_dir():
            for candidate in outdir.iterdir():
                if (
                    candidate.is_file()
                    and candidate.stem == src.stem
                    and candidate.stat().st_size > 0
                    and candidate.suffix.lower() == f".{target_ext}"
                ):
                    return candidate
        raise OfficeEngineError(
            "LibreOffice could not convert this file. It may be damaged, password-protected, "
            "or use features the converter does not support."
        )
    return expected
