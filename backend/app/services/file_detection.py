"""Real file-type detection, upload validation and filename sanitisation.

Validation layers:
1. Extension allow-list.
2. Declared MIME type must be compatible with the extension (generic types allowed).
3. Magic bytes / container structure must match the declared extension.
4. Format parser sanity checks (corrupt PDFs, images, ZIP containers are rejected).
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path

import olefile
from PIL import Image, UnidentifiedImageError

from app.converters.registry import EXTENSION_TO_FORMAT, FORMAT_SPECS, get_format_spec, normalize_format


class FileValidationError(ValueError):
    """Raised when an uploaded file is invalid, unsafe or does not match its extension."""


MIME_BY_FORMAT: dict[str, str] = {
    "pdf": "application/pdf",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
    "rtf": "application/rtf",
    "odt": "application/vnd.oasis.opendocument.text",
    "ppt": "application/vnd.ms-powerpoint",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "odp": "application/vnd.oasis.opendocument.presentation",
    "xls": "application/vnd.ms-excel",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv",
    "ods": "application/vnd.oasis.opendocument.spreadsheet",
    "jpg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "bmp": "image/bmp",
    "tiff": "image/tiff",
}

GENERIC_MIMES = {
    "",
    "application/octet-stream",
    "binary/octet-stream",
    "application/zip",
    "application/x-zip-compressed",
    "application/download",
    "application/force-download",
}

# MIME types browsers / operating systems commonly report for each format.
ALLOWED_DECLARED_MIMES: dict[str, set[str]] = {
    "pdf": {"application/pdf", "application/x-pdf"},
    "doc": {"application/msword", "application/vnd.ms-word", "application/x-msword"},
    "docx": {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/zip",
        "application/x-zip-compressed",
    },
    "txt": {"text/plain", "text/*"},
    "rtf": {"application/rtf", "text/rtf", "application/x-rtf", "text/*"},
    "odt": {"application/vnd.oasis.opendocument.text", "application/zip", "application/x-zip-compressed"},
    "ppt": {"application/vnd.ms-powerpoint", "application/mspowerpoint", "application/x-mspowerpoint"},
    "pptx": {
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "application/zip",
        "application/x-zip-compressed",
    },
    "odp": {"application/vnd.oasis.opendocument.presentation", "application/zip", "application/x-zip-compressed"},
    "xls": {"application/vnd.ms-excel", "application/msexcel", "application/x-msexcel"},
    "xlsx": {
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/zip",
        "application/x-zip-compressed",
    },
    "csv": {"text/csv", "application/csv", "application/vnd.ms-excel", "text/plain", "text/*"},
    "ods": {"application/vnd.oasis.opendocument.spreadsheet", "application/zip", "application/x-zip-compressed"},
    "jpg": {"image/jpeg", "image/jpg", "image/pjpeg"},
    "png": {"image/png", "image/x-png"},
    "webp": {"image/webp"},
    "bmp": {"image/bmp", "image/x-ms-bmp", "image/x-bmp"},
    "tiff": {"image/tiff", "image/tif", "image/x-tiff"},
}

ZIP = "application/zip"


@dataclass
class DetectedFile:
    format: str
    label: str
    category: str
    mime_type: str
    extension: str
    size: int


def sanitize_filename(name: str | None) -> str:
    """Return a safe display filename: no path components, control characters
    or platform-reserved trailing characters. The name is never used as a
    filesystem path by the application."""
    raw = (name or "").replace("\\", "/").split("/")[-1]
    raw = unicodedata.normalize("NFC", raw)
    raw = "".join(ch for ch in raw if ch >= " " and ch != "\x7f")
    raw = raw.strip().strip(".").strip()
    if not raw:
        raw = "untitled"
    # Strip characters that are invalid on Windows / awkward in headers.
    raw = re.sub(r'[<>:"|?*\x00-\x1f]', "_", raw)
    if len(raw) > 200:
        stem, dot, ext = raw.rpartition(".")
        if dot and len(ext) <= 12:
            raw = stem[: 200 - len(ext) - 1].rstrip() + "." + ext
        else:
            raw = raw[:200]
    return raw


def split_name_and_extension(filename: str) -> tuple[str, str]:
    cleaned = sanitize_filename(filename)
    if "." not in cleaned:
        return cleaned, ""
    stem, _, ext = cleaned.rpartition(".")
    return (stem or "untitled"), ext.lower()


def extension_of(filename: str) -> str:
    return split_name_and_extension(filename)[1]


def _is_text_bytes(sample: bytes) -> bool:
    if not sample:
        return False
    if b"\x00" in sample:
        return False
    # Try strict UTF-8 first, then cp1252 (common for Windows text exports).
    try:
        sample.decode("utf-8")
        return True
    except UnicodeDecodeError:
        pass
    try:
        sample.decode("cp1252")
        return True
    except UnicodeDecodeError:
        return False


def _inspect_zip(path: Path) -> tuple[str | None, str | None]:
    """Return (format, error) for a ZIP-based container."""
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            if "mimetype" in names:
                try:
                    mimetype = zf.read("mimetype").decode("ascii", errors="ignore").strip()
                except Exception:
                    mimetype = ""
                mapping = {
                    "application/vnd.oasis.opendocument.text": "odt",
                    "application/vnd.oasis.opendocument.spreadsheet": "ods",
                    "application/vnd.oasis.opendocument.presentation": "odp",
                }
                if mimetype in mapping:
                    return mapping[mimetype], None
                return None, "The OpenDocument container has an unrecognised mimetype."
            if "word/document.xml" in names:
                return "docx", None
            if "xl/workbook.xml" in names:
                return "xlsx", None
            if "ppt/presentation.xml" in names:
                return "pptx", None
            return None, "The ZIP archive is not a supported Word, Excel, PowerPoint or OpenDocument file."
    except zipfile.BadZipFile:
        return None, "The file is not a valid Office/OpenDocument package (corrupt ZIP container)."
    except Exception:
        return None, "The file could not be read as a valid Office/OpenDocument package."


def _inspect_ole(path: Path) -> tuple[str | None, str | None]:
    try:
        if not olefile.isOleFile(str(path)):
            return None, "The file is not a valid legacy Office document."
        with olefile.OleFileIO(str(path)) as ole:
            streams = {"/".join(entry) for entry in ole.listdir()}
            if "EncryptedPackage" in streams or "EncryptionInfo" in streams:
                return None, "Password-protected Office files are not supported. Remove the password and try again."
            if "WordDocument" in streams:
                return "doc", None
            if "Workbook" in streams or "Book" in streams:
                return "xls", None
            if "PowerPoint Document" in streams:
                return "ppt", None
        return None, "The OLE container is not a supported Word, Excel or PowerPoint document."
    except Exception:
        return None, "The legacy Office document appears to be corrupt or unreadable."


def _inspect_image(path: Path, declared: str) -> tuple[str | None, str | None]:
    try:
        with Image.open(path) as img:
            img.verify()
        with Image.open(path) as img:
            img.load()
            detected = (img.format or "").upper()
            width, height = img.size
            if width < 1 or height < 1:
                return None, "The image has invalid dimensions."
            if width > 30000 or height > 30000:
                return None, "The image dimensions are too large to process safely."
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        return None, "The image is corrupt or not a valid image file."
    mapping = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "BMP": "bmp", "TIFF": "tiff"}
    fmt = mapping.get(detected)
    if not fmt:
        return None, f"The image format ({detected or 'unknown'}) is not supported."
    return fmt, None


def _inspect_pdf(path: Path) -> tuple[bool, str | None]:
    header = path.open("rb").read(8)
    if not header.startswith(b"%PDF-"):
        return False, "The file does not contain a valid PDF signature."
    try:
        import fitz  # PyMuPDF

        with fitz.open(str(path)) as doc:
            if doc.needs_pass:
                return False, "Password-protected PDFs are not supported. Remove the password and try again."
            if doc.page_count < 1:
                return False, "The PDF contains no pages."
            # Touch the first page to surface corrupt xref streams early.
            _ = doc[0].rect
    except Exception:
        return False, "The PDF is corrupt or could not be opened."
    return True, None


def detect_file_format(path: Path, filename: str) -> tuple[str | None, str | None]:
    """Detect the actual format from content. Returns (format, error)."""
    ext = extension_of(filename)
    declared = EXTENSION_TO_FORMAT.get(ext)
    if not declared:
        return None, f"Files of type '.{ext or '?'}' are not supported."
    if not path.exists() or not path.is_file():
        return None, "The uploaded file could not be read."

    try:
        with path.open("rb") as handle:
            head = handle.read(8192)
    except OSError:
        return None, "The uploaded file could not be read."

    if len(head) == 0:
        return None, "The file is empty."

    # PDF
    if head.startswith(b"%PDF-"):
        if declared != "pdf":
            return None, f"File type mismatch: the content is a PDF but the file is named '.{ext}'."
        ok, err = _inspect_pdf(path)
        return ("pdf", None) if ok else (None, err)
    if declared == "pdf":
        return None, "The file has a .pdf extension but does not contain a valid PDF signature."

    # ZIP-based formats
    if head.startswith(b"PK\x03\x04") or head.startswith(b"PK\x05\x06") or head.startswith(b"PK\x07\x08"):
        actual, err = _inspect_zip(path)
        if err:
            return None, err
        if actual != declared:
            return None, (
                f"File type mismatch: the content is {FORMAT_SPECS[actual]['label']} "
                f"but the file is named '.{ext}'."
            )
        return actual, None

    # Legacy OLE formats
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        actual, err = _inspect_ole(path)
        if err:
            return None, err
        if actual != declared:
            return None, (
                f"File type mismatch: the content is {FORMAT_SPECS[actual]['label']} "
                f"but the file is named '.{ext}'."
            )
        return actual, None

    # Images
    if declared in {"jpg", "png", "webp", "bmp", "tiff"}:
        actual, err = _inspect_image(path, declared)
        if err:
            return None, err
        if actual != declared:
            return None, (
                f"File type mismatch: the content is {FORMAT_SPECS[actual]['label']} "
                f"but the file is named '.{ext}'."
            )
        return actual, None

    # RTF
    if declared == "rtf":
        if not head.lstrip().startswith(b"{\\rtf"):
            return None, "The file has a .rtf extension but does not contain an RTF header."
        return "rtf", None

    # Plain text & CSV
    if declared in {"txt", "csv"}:
        sample = path.open("rb").read(65536)
        if not _is_text_bytes(sample):
            return None, (
                f"The file has a .{ext} extension but contains binary data that does not match "
                f"{FORMAT_SPECS[declared]['label']}. Rename it with the correct extension or export it again."
            )
        if declared == "csv":
            # Must be parseable as delimited text. Try common delimiters.
            for encoding in ("utf-8-sig", "cp1252", "latin-1"):
                try:
                    text = sample.decode(encoding)
                    break
                except UnicodeDecodeError:
                    continue
            else:
                return None, "The CSV file could not be decoded as text."
            try:
                dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
                _ = list(csv.reader(io.StringIO(text[:4096]), dialect))
            except csv.Error:
                # Fall back to comma parsing; a single-column CSV is still valid.
                if "," not in text and ";" not in text and "\t" not in text and "|" not in text:
                    return None, "The file has a .csv extension but no delimited rows were found."
        return declared, None

    # Declared Office/ODF extension but content did not match any container.
    if declared in {"doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp"}:
        return None, (
            f"File type mismatch: the file is named '.{ext}' but its content is not a valid "
            f"{FORMAT_SPECS[declared]['label']} document."
        )

    return None, "Unsupported or unrecognised file format."


def _mime_matches(declared_mime: str, expected_mime: str, allowed: set[str], filename_ext: str) -> bool:
    if declared_mime in GENERIC_MIMES:
        return True
    if declared_mime == expected_mime:
        return True
    if expected_mime in declared_mime and expected_mime != "":
        return True
    if declared_mime in allowed:
        return True
    # Wildcards like text/* accept any text/* type.
    if "text/*" in allowed and declared_mime.startswith("text/"):
        return True
    return False


def detect_and_validate_upload(
    path: Path,
    filename: str,
    declared_mime: str | None,
    *,
    allowed_formats: set[str] | None = None,
    max_bytes: int | None = None,
) -> DetectedFile:
    """Validate an uploaded file end-to-end and return its detected metadata."""
    if not filename:
        raise FileValidationError("No filename was provided.")
    cleaned_name = sanitize_filename(filename)
    ext = extension_of(cleaned_name)
    declared_format = EXTENSION_TO_FORMAT.get(ext)
    if not declared_format:
        raise FileValidationError(
            f"Files of type '.{ext or '?'}' are not supported. Supported formats: "
            + ", ".join(sorted({e.upper() for spec in FORMAT_SPECS.values() for e in spec["extensions"]}))
            + "."
        )
    if allowed_formats is not None and declared_format not in allowed_formats:
        raise FileValidationError(
            f"{FORMAT_SPECS[declared_format]['label']} files are not accepted here."
        )
    if not path.exists() or not path.is_file():
        raise FileValidationError("The uploaded file could not be read.")
    size = path.stat().st_size
    if size <= 0:
        raise FileValidationError("The file is empty.")
    if max_bytes is not None and size > max_bytes:
        raise FileValidationError(
            f"The file is too large ({size / (1024 * 1024):.1f} MB). The maximum allowed size is "
            f"{max_bytes / (1024 * 1024):.0f} MB."
        )

    mime = (declared_mime or "").split(";")[0].strip().lower()
    expected_mime = MIME_BY_FORMAT[declared_format]
    allowed_mimes = ALLOWED_DECLARED_MIMES[declared_format] | {expected_mime}
    if not _mime_matches(mime, expected_mime, allowed_mimes, ext):
        raise FileValidationError(
            f"File type mismatch: the upload reported MIME type '{mime}', which does not match "
            f"the '.{ext}' extension."
        )

    actual_format, error = detect_file_format(path, cleaned_name)
    if error or not actual_format:
        raise FileValidationError(error or "The file could not be validated.")
    if actual_format != declared_format:
        raise FileValidationError(
            f"File type mismatch: '.{ext}' does not match the detected content ({actual_format.upper()})."
        )

    spec = get_format_spec(actual_format)
    return DetectedFile(
        format=actual_format,
        label=spec["label"],
        category=spec["category"],
        mime_type=expected_mime,
        extension=ext,
        size=size,
    )


def verify_generated_output(path: Path, expected_format: str) -> None:
    """Confirm that a conversion engine produced a real file of the expected format."""
    if not path.exists() or not path.is_file():
        raise RuntimeError("The processor did not produce an output file.")
    if path.stat().st_size == 0:
        raise RuntimeError("The processor produced an empty output file.")
    dummy_ext = "jpg" if expected_format == "jpg" else expected_format
    actual, error = detect_file_format(path, f"output.{dummy_ext}")
    if error or actual != expected_format:
        raise RuntimeError(
            f"Generated output failed validation as {expected_format.upper()}"
            + (f": {error}" if error else ".")
        )


def normalize_mime_type(mime: str | None) -> str | None:
    if not mime:
        return None
    cleaned = mime.split(";")[0].strip().lower()
    return cleaned or None


def normalize_format_or_none(ext_or_format: str) -> str | None:
    return normalize_format(ext_or_format)
