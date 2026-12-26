"""Centralized conversion compatibility registry.

Every conversion route that the application exposes is declared here together
with the engine that performs it, whether OCR is required, how faithfully
layout is reconstructed, whether the output is editable, whether AI grammar
correction can be applied, and the known limitations of the route.

The frontend reads this registry through ``GET /api/converter/formats`` so the
UI can never offer a conversion that has no implemented processing route.
"""
from __future__ import annotations

import importlib.util
from dataclasses import dataclass, field
from pathlib import Path

# --------------------------------------------------------------------------- formats

FORMAT_SPECS: dict[str, dict] = {
    "pdf": {"label": "PDF", "category": "document", "extensions": ["pdf"]},
    "doc": {"label": "DOC", "category": "document", "extensions": ["doc"]},
    "docx": {"label": "DOCX", "category": "document", "extensions": ["docx"]},
    "txt": {"label": "TXT", "category": "document", "extensions": ["txt"]},
    "rtf": {"label": "RTF", "category": "document", "extensions": ["rtf"]},
    "odt": {"label": "ODT", "category": "document", "extensions": ["odt"]},
    "ppt": {"label": "PPT", "category": "presentation", "extensions": ["ppt"]},
    "pptx": {"label": "PPTX", "category": "presentation", "extensions": ["pptx"]},
    "odp": {"label": "ODP", "category": "presentation", "extensions": ["odp"]},
    "xls": {"label": "XLS", "category": "spreadsheet", "extensions": ["xls"]},
    "xlsx": {"label": "XLSX", "category": "spreadsheet", "extensions": ["xlsx"]},
    "csv": {"label": "CSV", "category": "spreadsheet", "extensions": ["csv"]},
    "ods": {"label": "ODS", "category": "spreadsheet", "extensions": ["ods"]},
    "jpg": {"label": "JPG", "category": "image", "extensions": ["jpg", "jpeg"]},
    "png": {"label": "PNG", "category": "image", "extensions": ["png"]},
    "webp": {"label": "WEBP", "category": "image", "extensions": ["webp"]},
    "bmp": {"label": "BMP", "category": "image", "extensions": ["bmp"]},
    "tiff": {"label": "TIFF", "category": "image", "extensions": ["tiff", "tif"]},
}

INPUT_FORMAT_ORDER = [
    "pdf", "doc", "docx", "txt", "rtf", "odt",
    "ppt", "pptx", "odp",
    "xls", "xlsx", "csv", "ods",
    "jpg", "png", "webp", "bmp", "tiff",
]

OUTPUT_FORMAT_ORDER = [
    "pdf", "docx", "pptx", "xlsx", "csv", "txt", "rtf", "jpg", "png", "webp", "odt", "ods",
]

EXTENSION_TO_FORMAT: dict[str, str] = {}
for _fmt, _spec in FORMAT_SPECS.items():
    for _ext in _spec["extensions"]:
        EXTENSION_TO_FORMAT[_ext] = _fmt

IMAGE_INPUTS = ["jpg", "png", "webp", "bmp", "tiff"]
IMAGE_OUTPUTS = ["jpg", "png", "webp"]
DOC_INPUTS = ["doc", "docx", "txt", "rtf", "odt"]
PRESENTATION_INPUTS = ["ppt", "pptx", "odp"]
SPREADSHEET_INPUTS = ["xls", "xlsx", "csv", "ods"]

# Format labels for friendly download filenames.
OUTPUT_EXTENSIONS = {fmt: fmt for fmt in OUTPUT_FORMAT_ORDER}

# --------------------------------------------------------------------------- route model


@dataclass(frozen=True)
class Route:
    input_format: str
    output_format: str
    engine_key: str
    engine_label: str
    handler: str
    requires_ocr: bool = False
    grammar_supported: bool = False
    layout_reconstruction: str = "preserved"  # preserved | approximate | not_applicable
    editable_output: bool = True
    limitations: tuple[str, ...] = field(default_factory=tuple)

    @property
    def output_label(self) -> str:
        return FORMAT_SPECS[self.output_format]["label"]


_ROUTES: dict[tuple[str, str], Route] = {}


def _add(
    input_format: str,
    output_format: str,
    engine_key: str,
    engine_label: str,
    handler: str,
    *,
    ocr: bool = False,
    grammar: bool = False,
    layout: str = "preserved",
    editable: bool = True,
    limitations: tuple[str, ...] = (),
) -> None:
    assert input_format in FORMAT_SPECS, input_format
    assert output_format in OUTPUT_FORMAT_ORDER, output_format
    assert input_format != output_format, f"same-format route {input_format}"
    key = (input_format, output_format)
    if key in _ROUTES:
        return
    _ROUTES[key] = Route(
        input_format=input_format,
        output_format=output_format,
        engine_key=engine_key,
        engine_label=engine_label,
        handler=handler,
        requires_ocr=ocr,
        grammar_supported=grammar,
        layout_reconstruction=layout,
        editable_output=editable,
        limitations=tuple(limitations),
    )


# --------------------------------------------------------------------------- PDF routes

_add(
    "pdf", "docx", "pymupdf", "PyMuPDF + python-docx", "pdf_to_docx",
    grammar=True, layout="approximate", editable=True,
    limitations=(
        "Layout is reconstructed approximately: complex multi-column pages, exact fonts and floating elements may shift.",
        "Vector drawings, form fields, annotations and embedded files are not reproduced.",
        "Scanned (image-only) PDFs are not OCR'd on this route. Export pages to PNG/JPG and use the image OCR routes instead.",
    ),
)
_add(
    "pdf", "txt", "pymupdf", "PyMuPDF", "pdf_to_txt",
    grammar=True, layout="not_applicable", editable=True,
    limitations=(
        "Text-only output: images, tables and formatting are not preserved.",
        "Scanned PDFs without a text layer are not OCR'd on this route.",
    ),
)
_add(
    "pdf", "xlsx", "pymupdf", "PyMuPDF (table extraction)", "pdf_to_xlsx",
    grammar=True, layout="approximate", editable=True,
    limitations=(
        "Only ruled tables detected by PyMuPDF are exported, one worksheet per table.",
        "If no tables are detected the conversion fails with an explanation instead of producing an empty file.",
        "Text outside tables is not exported; merged cells may be approximated.",
    ),
)
for _img_out, _img_label in (("jpg", "JPG"), ("png", "PNG"), ("webp", "WEBP")):
    _add(
        "pdf", _img_out, "pymupdf", "PyMuPDF", "pdf_to_image",
        layout="preserved", editable=False,
        limitations=(
            "Only single-page PDFs are supported for image output.",
            f"Pages are rasterised at 180 DPI into {_img_label}; text is no longer selectable.",
        ),
    )

# --------------------------------------------------------------------------- editable document routes

_LO_TEXT_LIMIT = "LibreOffice renders the document; minor font or spacing differences from Microsoft Office are possible."
_LO_FORMAT_LIMIT = "Converted with LibreOffice; complex layouts, tracked changes or embedded objects may be approximated."

for _src in DOC_INPUTS:
    if _src != "pdf":
        _add(
            _src, "pdf", "libreoffice", "LibreOffice", "editable_document_convert",
            layout="preserved", editable=False,
            limitations=(_LO_TEXT_LIMIT,),
        )
    for _dst in ("docx", "odt", "rtf", "txt"):
        if _dst == _src:
            continue
        _limitations: list[str] = []
        if _dst == "txt":
            _limitations.append(
                "Text-only output: paragraph and table cell text is extracted; images, table borders and formatting are not preserved."
            )
        else:
            _limitations.append(_LO_FORMAT_LIMIT)
        if _src in ("doc", "odt", "rtf", "txt"):
            _limitations.append("Legacy or alternative formats are normalised through LibreOffice before conversion.")
        if _dst == "txt":
            if _src == "docx":
                _engine_key, _engine_label = "python-docx", "python-docx"
            else:
                _engine_key, _engine_label = "libreoffice", "LibreOffice + python-docx"
        else:
            _engine_key, _engine_label = "libreoffice", "LibreOffice"
        _add(
            _src, _dst, _engine_key, _engine_label, "editable_document_convert",
            grammar=True, layout="not_applicable" if _dst == "txt" else "approximate", editable=True,
            limitations=tuple(_limitations),
        )

# PDF is handled by pdf_to_docx / pdf_to_txt above.

# --------------------------------------------------------------------------- presentation routes

_PPTX_LAYOUT_LIMIT = "Converted with LibreOffice; complex animations, transitions and embedded media may differ."
for _src in PRESENTATION_INPUTS:
    _add(
        _src, "pdf", "libreoffice", "LibreOffice", "office_direct",
        layout="preserved", editable=False,
        limitations=(_PPTX_LAYOUT_LIMIT,),
    )

_add(
    "ppt", "pptx", "libreoffice", "LibreOffice", "presentation_to_pptx",
    grammar=True, layout="approximate", editable=True,
    limitations=(_PPTX_LAYOUT_LIMIT,),
)
_add(
    "odp", "pptx", "libreoffice", "LibreOffice", "presentation_to_pptx",
    grammar=True, layout="approximate", editable=True,
    limitations=(_PPTX_LAYOUT_LIMIT,),
)
for _src in PRESENTATION_INPUTS:
    _add(
        _src, "txt", "python-pptx", "python-pptx", "presentation_to_text",
        grammar=True, layout="not_applicable", editable=True,
        limitations=(
            "Text-only output: slide layout, images, charts and formatting are lost.",
            "Speaker notes are not included.",
            "Sources other than PPTX are first converted to PPTX with LibreOffice.",
        ),
    )
    _add(
        _src, "docx", "python-pptx", "python-pptx + python-docx", "presentation_to_docx",
        grammar=True, layout="approximate", editable=True,
        limitations=(
            "Each slide becomes a heading with its text, lists and tables in reading order.",
            "Slide positioning, themes, graphics, charts and animations are not preserved.",
            "Sources other than PPTX are first converted to PPTX with LibreOffice.",
        ),
    )

# --------------------------------------------------------------------------- spreadsheet routes

_add(
    "xlsx", "pdf", "libreoffice", "LibreOffice", "spreadsheet_to_pdf",
    layout="preserved", editable=False,
    limitations=(
        "All worksheets are rendered according to the workbook's page setup; set print areas for predictable pagination.",
        "Formula results are calculated by LibreOffice.",
    ),
)
_add(
    "xls", "pdf", "libreoffice", "LibreOffice", "spreadsheet_to_pdf",
    layout="preserved", editable=False,
    limitations=(
        "All worksheets are rendered according to the workbook's page setup; set print areas for predictable pagination.",
        "Legacy .xls formatting may be slightly approximated by LibreOffice.",
    ),
)
_add(
    "ods", "pdf", "libreoffice", "LibreOffice", "spreadsheet_to_pdf",
    layout="preserved", editable=False,
    limitations=(
        "All worksheets are rendered according to the workbook's page setup; set print areas for predictable pagination.",
        "Formula results are calculated by LibreOffice.",
    ),
)
_add(
    "csv", "pdf", "libreoffice", "openpyxl + LibreOffice", "spreadsheet_to_pdf",
    layout="approximate", editable=False,
    limitations=(
        "CSV is parsed into a spreadsheet first, then rendered by LibreOffice using default page settings.",
        "Very wide sheets may split across multiple pages.",
    ),
)

# Spreadsheet -> XLSX / ODS (editable spreadsheet outputs)
for _src in SPREADSHEET_INPUTS:
    for _dst in ("xlsx", "ods"):
        if _src == _dst:
            continue
        _lim = [
            "Only cell values, basic cell styles and formulas are preserved; macros, charts and pivot tables may be lost.",
            "Sources other than XLSX are normalised through LibreOffice first.",
        ]
        if _src == "csv":
            _lim = [
                "CSV values are typed: numbers become numeric cells, everything else stays text.",
                "Delimiter is detected automatically (comma, semicolon, tab or pipe); cell formatting is not part of CSV.",
            ]
        _add(
            _src, _dst, "libreoffice", "openpyxl + LibreOffice", "spreadsheet_to_spreadsheet",
            grammar=True, layout="approximate", editable=True, limitations=tuple(_lim),
        )

# Spreadsheet -> CSV
for _src in ("xlsx", "xls", "ods"):
    _add(
        _src, "csv", "openpyxl", "openpyxl / LibreOffice", "spreadsheet_to_csv",
        grammar=True, layout="not_applicable", editable=True,
        limitations=(
            "Only the active (first) worksheet is exported.",
            "Formulas are exported as their cached results when available; formatting, charts and images are lost.",
            "Values are written as UTF-8 text.",
        ),
    )

# --------------------------------------------------------------------------- image routes

for _src in IMAGE_INPUTS:
    for _dst in IMAGE_OUTPUTS:
        if _src == _dst:
            continue
        _lim_img: list[str] = []
        if _dst == "jpg":
            _lim_img.append("Transparency is flattened onto a white background for JPEG output.")
        if _dst == "webp":
            _lim_img.append("Saved as lossy WebP at quality 92.")
        if _dst == "png":
            _lim_img.append(
                "PNG output is lossless; converting from lossy JPG/WebP does not restore lost detail and may produce large files."
            )
        if _src == "tiff":
            _lim_img.append("Only the first frame of a multi-page TIFF is converted.")
        _add(
            _src, _dst, "pillow", "Pillow", "image_to_image",
            layout="preserved", editable=False, limitations=tuple(_lim_img),
        )
    _add(
        _src, "pdf", "pillow", "Pillow", "image_to_pdf",
        layout="preserved", editable=False,
        limitations=(
            "This is an original-image PDF: the image is embedded as a single raster PDF page with no text layer (not searchable and not editable).",
            "A searchable PDF with an invisible OCR text layer can be downloaded separately from the OCR review panel after an OCR conversion; it is still not editable.",
            "EXIF orientation is applied before embedding.",
            "Only the first frame of a multi-page TIFF is embedded.",
        ),
    )

_OCR_LOW_CONF = "Low-confidence OCR text may require manual review; a warning is shown when confidence is low."
_OCR_HANDWRITING = (
    "Handwriting is not reliably recognised by the bundled RapidOCR printed-text model. "
    "Handwritten/signature regions are flagged as heuristic layout regions for manual review, not transcribed as fact."
)
for _src in IMAGE_INPUTS:
    _add(
        _src, "docx", "ocr", "PaddleOCR/RapidOCR + python-docx", "image_to_docx",
        ocr=True, grammar=True, layout="approximate", editable=True,
        limitations=(
            "Headings, paragraphs, grid tables (including merged/empty cells, borders and relative column widths) and detected signature areas are reconstructed in Word; exact fonts, positions and graphics are approximated.",
            "Tables detected by grid-line analysis are inserted as real Word tables.",
            _OCR_HANDWRITING,
            _OCR_LOW_CONF,
        ),
    )
    _add(
        _src, "txt", "ocr", "PaddleOCR/RapidOCR", "image_to_txt",
        ocr=True, grammar=True, layout="not_applicable", editable=True,
        limitations=(
            "Text is reconstructed from OCR in reading order; layout is not preserved.",
            _OCR_HANDWRITING,
            _OCR_LOW_CONF,
        ),
    )
    _add(
        _src, "pptx", "ocr", "PaddleOCR/RapidOCR + python-pptx", "image_to_pptx",
        ocr=True, grammar=True, layout="approximate", editable=True,
        limitations=(
            "Editable slides are generated from OCR text; the original visual layout is not preserved.",
            _OCR_HANDWRITING,
            _OCR_LOW_CONF,
        ),
    )
    _add(
        _src, "xlsx", "ocr", "PaddleOCR/RapidOCR + OpenCV + openpyxl", "image_to_xlsx",
        ocr=True, grammar=True, layout="approximate", editable=True,
        limitations=(
            "Only table structures (grid lines or clearly aligned columns) are exported as real spreadsheet cells; the image is never embedded.",
            "Detected merged cells, empty rows/cells, borders, alignment and row/column dimensions are preserved; text stays in its detected column.",
            "If no table is detected the conversion fails with an explanation.",
            _OCR_HANDWRITING,
            _OCR_LOW_CONF,
        ),
    )


# --------------------------------------------------------------------------- public helpers


def normalize_format(value: str) -> str | None:
    """Map an extension or format name to a canonical registry format id."""
    if not value:
        return None
    cleaned = value.strip().lower().lstrip(".")
    return EXTENSION_TO_FORMAT.get(cleaned)


def get_format_spec(fmt: str) -> dict:
    return FORMAT_SPECS[fmt]


def get_route(input_format: str, output_format: str) -> Route | None:
    return _ROUTES.get((input_format, output_format))


def routes_for_input(input_format: str) -> list[Route]:
    return [
        _ROUTES[(input_format, out)]
        for out in OUTPUT_FORMAT_ORDER
        if (input_format, out) in _ROUTES
    ]


def all_routes() -> list[Route]:
    return [
        _ROUTES[(inp, out)]
        for inp in INPUT_FORMAT_ORDER
        for out in OUTPUT_FORMAT_ORDER
        if (inp, out) in _ROUTES
    ]


def is_output_format(fmt: str) -> bool:
    return fmt in OUTPUT_FORMAT_ORDER


def extension_for_output(fmt: str) -> str:
    return OUTPUT_EXTENSIONS[fmt]


# --------------------------------------------------------------------------- engine status


def ocr_available() -> bool:
    return (
        importlib.util.find_spec("paddleocr") is not None
        or importlib.util.find_spec("rapidocr_onnxruntime") is not None
    )


def selected_ocr_engine() -> str:
    from app.core.config import settings

    choice = (settings.ocr_engine or "auto").lower()
    has_paddle = importlib.util.find_spec("paddleocr") is not None
    has_rapid = importlib.util.find_spec("rapidocr_onnxruntime") is not None
    if choice == "paddle":
        return "paddle" if has_paddle else "unavailable"
    if choice == "rapid":
        return "rapid" if has_rapid else "unavailable"
    if has_paddle:
        return "paddle"
    if has_rapid:
        return "rapid"
    return "unavailable"


def engine_status() -> dict[str, bool]:
    from app.services.office import get_libreoffice_path

    return {
        "libreoffice": bool(get_libreoffice_path()),
        "pymupdf": True,
        "python-docx": True,
        "python-pptx": True,
        "openpyxl": True,
        "pillow": True,
        "ocr": ocr_available(),
    }
