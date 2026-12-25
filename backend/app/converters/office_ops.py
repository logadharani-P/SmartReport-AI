"""LibreOffice-backed conversion handlers (documents, presentations, spreadsheets)."""
from __future__ import annotations

import shutil
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

from app.converters.common import ConversionContext, ConversionError, require_libreoffice
from app.services.grammar import (
    correct_docx_file,
    correct_plain_text,
    correct_pptx_file,
    read_text_file,
    write_text_file,
)
from app.services.office import OfficeEngineError, lo_convert

_EDITABLE_DOC_TARGETS = {"docx", "odt", "rtf", "txt"}


def lo_step(ctx: ConversionContext, src: Path, src_ext: str, dst_ext: str, label: str = "lo") -> Path:
    """Copy *src* into a fresh step directory and convert it with LibreOffice."""
    require_libreoffice()
    step_dir = ctx.new_step_dir(label)
    staged = step_dir / f"input.{src_ext.lower()}"
    if src.resolve() != staged.resolve():
        shutil.copyfile(src, staged)
    try:
        return lo_convert(staged, dst_ext, step_dir)
    except OfficeEngineError as exc:
        raise ConversionError(str(exc)) from exc


def office_direct(ctx: ConversionContext) -> Path:
    """Direct single-step LibreOffice conversion (used for XX -> PDF routes)."""
    ctx.progress(30, "Converting with LibreOffice")
    out = lo_step(ctx, ctx.source_path, ctx.src_format, ctx.dst_format, "convert")
    ctx.progress(85, "Validating generated file")
    return out


# --------------------------------------------------------------------------- plain text helpers


def docx_to_plain_text(path: Path) -> str:
    """Extract readable text from a DOCX in document order without LibreOffice.

    Paragraphs become lines and table rows become tab-separated lines. Text-only
    output intentionally does not preserve fonts, images or table borders.
    """
    try:
        doc = Document(str(path))
    except Exception as exc:
        raise ConversionError("The Word document could not be read as text.") from exc

    lines: list[str] = []
    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            text = Paragraph(child, doc).text.replace("\r", "").strip()
            if text:
                lines.append(text)
        elif child.tag == qn("w:tbl"):
            table = Table(child, doc)
            table_added = False
            for row in table.rows:
                cells: list[str] = []
                seen_cells: set[object] = set()
                for cell in row.cells:
                    if cell._tc in seen_cells:
                        continue
                    seen_cells.add(cell._tc)
                    cell_text = " ".join(
                        p.text.strip() for p in cell.paragraphs if p.text and p.text.strip()
                    )
                    cells.append(cell_text)
                while cells and not cells[-1]:
                    cells.pop()
                if any(cells):
                    lines.append("\t".join(cells))
                    table_added = True
            if table_added:
                lines.append("")
    return "\n".join(lines).strip()


def _write_docx_as_text(ctx: ConversionContext, docx_path: Path) -> Path:
    ctx.progress(80, "Extracting plain text")
    text = docx_to_plain_text(docx_path)
    if not text.strip():
        raise ConversionError("No readable text was found in this document.")
    out_path = ctx.workdir / "document_text.txt"
    write_text_file(out_path, text + "\n")
    return out_path


def _document_to_txt(ctx: ConversionContext) -> Path:
    """DOC/DOCX/TXT/RTF/ODT -> TXT.

    DOCX text is read directly with python-docx. Other formats are normalised
    to DOCX with LibreOffice first. This avoids LibreOffice's unreliable plain
    text export filter, which can stall while writing its temporary output.
    """
    if ctx.src_format == "txt":
        ctx.progress(25, "Reading plain text")
        text = read_text_file(ctx.source_path)
        if not text.strip():
            raise ConversionError("The text file is empty.")
        if ctx.grammar:
            ctx.progress(55, "Correcting grammar with AI")
            text = correct_plain_text(text)
        ctx.progress(85, "Writing plain text")
        out_path = ctx.workdir / "document_text.txt"
        write_text_file(out_path, text)
        return out_path

    if ctx.src_format == "docx":
        if ctx.grammar:
            step_dir = ctx.new_step_dir("editable")
            editable_path = step_dir / "corrected.docx"
            shutil.copyfile(ctx.source_path, editable_path)
        else:
            editable_path = ctx.source_path
    else:
        ctx.progress(25, "Normalising document with LibreOffice")
        editable_path = lo_step(ctx, ctx.source_path, ctx.src_format, "docx", "normalise")

    if ctx.grammar:
        ctx.progress(55, "Correcting grammar with AI")
        segments = correct_docx_file(editable_path)
        if segments == 0:
            ctx.warn("No editable paragraph text was found for grammar correction; the document was converted unchanged.")
    return _write_docx_as_text(ctx, editable_path)


# --------------------------------------------------------------------------- documents


def editable_document_convert(ctx: ConversionContext) -> Path:
    """DOC/DOCX/TXT/RTF/ODT conversions. When grammar correction is enabled the
    source is normalised to an editable DOCX (or plain text), corrected, and then
    rendered to the requested target format."""
    dst = ctx.dst_format
    if dst == "txt":
        return _document_to_txt(ctx)

    grammar_applies = ctx.grammar and dst in _EDITABLE_DOC_TARGETS

    if not grammar_applies:
        ctx.progress(30, "Converting with LibreOffice")
        out = lo_step(ctx, ctx.source_path, ctx.src_format, dst, "convert")
        ctx.progress(85, "Validating generated file")
        return out

    if ctx.src_format == "txt":
        ctx.progress(25, "Reading plain text")
        text = read_text_file(ctx.source_path)
        if not text.strip():
            raise ConversionError("The text file is empty.")
        ctx.progress(45, "Correcting grammar with AI")
        corrected = correct_plain_text(text)
        step_dir = ctx.new_step_dir("corrected_text")
        corrected_path = step_dir / "corrected.txt"
        write_text_file(corrected_path, corrected)
        ctx.progress(75, "Rendering corrected document")
        out = lo_step(ctx, corrected_path, "txt", dst, "render")
        return out

    # For DOCX/DOC/ODT/RTF we first obtain a real DOCX to edit structurally.
    if ctx.src_format == "docx":
        step_dir = ctx.new_step_dir("editable")
        editable_path = step_dir / "corrected.docx"
        shutil.copyfile(ctx.source_path, editable_path)
    else:
        ctx.progress(25, "Normalising document with LibreOffice")
        normalised = lo_step(ctx, ctx.source_path, ctx.src_format, "docx", "normalise")
        step_dir = ctx.new_step_dir("editable")
        editable_path = step_dir / "corrected.docx"
        shutil.move(str(normalised), str(editable_path))

    ctx.progress(50, "Correcting grammar with AI")
    segments = correct_docx_file(editable_path)
    if segments == 0:
        ctx.warn("No editable paragraph text was found for grammar correction; the document was converted unchanged.")
    ctx.progress(75, "Rendering corrected document")
    if dst == "docx":
        return editable_path
    out = lo_step(ctx, editable_path, "docx", dst, "render")
    return out
