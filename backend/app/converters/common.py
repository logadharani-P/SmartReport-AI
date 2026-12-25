"""Shared conversion context, errors and helpers."""
from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from app.core.config import settings


class ConversionError(Exception):
    """An expected, user-facing conversion failure."""


class GrammarError(ConversionError):
    """AI grammar correction could not be completed."""


@dataclass
class ConversionContext:
    source_path: Path
    src_format: str
    dst_format: str
    workdir: Path
    grammar: bool = False
    progress_cb: Callable[[int, str], None] | None = None
    engine_label: str | None = None
    ocr_used: bool = False
    ocr_metadata: dict | None = None
    warnings: list[str] = field(default_factory=list)
    _step_counter: int = 0

    def progress(self, percent: int, stage: str) -> None:
        if self.progress_cb:
            self.progress_cb(max(0, min(100, int(percent))), stage)

    def warn(self, message: str) -> None:
        if message and message not in self.warnings:
            self.warnings.append(message)

    def new_step_dir(self, label: str = "step") -> Path:
        self._step_counter += 1
        path = self.workdir / f"{self._step_counter:02d}_{label}"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def lo_step(self, src: Path, src_ext: str, dst_ext: str, label: str = "lo") -> Path:
        """Run one isolated LibreOffice conversion step."""
        from app.converters.office_ops import lo_step

        return lo_step(self, src, src_ext, dst_ext, label)

    def copy_source_to(self, target_dir: Path, ext: str | None = None) -> Path:
        target_dir.mkdir(parents=True, exist_ok=True)
        dst = target_dir / f"source.{(ext or self.src_format).lower()}"
        shutil.copyfile(self.source_path, dst)
        return dst


def require_libreoffice() -> None:
    from app.services.office import get_libreoffice_path

    if not get_libreoffice_path():
        raise ConversionError(
            "This conversion requires LibreOffice, which is not configured on the server. "
            "Install LibreOffice or set LIBREOFFICE_PATH in the server environment."
        )


def ensure_parent(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    return path
