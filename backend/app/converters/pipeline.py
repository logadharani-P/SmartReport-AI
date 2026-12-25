"""Dispatch validated conversion routes to their processing handlers."""
from __future__ import annotations

from pathlib import Path

from app.converters import image_ops, ocr_ops, office_ops, pdf_ops, presentation_ops, spreadsheet_ops
from app.converters.common import ConversionContext, ConversionError
from app.converters.registry import Route

HANDLERS = {
    # PDF
    "pdf_to_docx": pdf_ops.pdf_to_docx,
    "pdf_to_txt": pdf_ops.pdf_to_txt,
    "pdf_to_xlsx": pdf_ops.pdf_to_xlsx,
    "pdf_to_image": pdf_ops.pdf_to_image,
    # Documents (LibreOffice)
    "editable_document_convert": office_ops.editable_document_convert,
    "office_direct": office_ops.office_direct,
    # Presentations
    "presentation_to_text": presentation_ops.presentation_to_text,
    "presentation_to_docx": presentation_ops.presentation_to_docx,
    "presentation_to_pptx": presentation_ops.presentation_to_pptx,
    # Spreadsheets
    "spreadsheet_to_csv": spreadsheet_ops.spreadsheet_to_csv,
    "spreadsheet_to_spreadsheet": spreadsheet_ops.spreadsheet_to_spreadsheet,
    "spreadsheet_to_pdf": spreadsheet_ops.spreadsheet_to_pdf,
    # Images
    "image_to_image": image_ops.image_to_image,
    "image_to_pdf": image_ops.image_to_pdf,
    # OCR
    "image_to_docx": ocr_ops.image_to_docx,
    "image_to_txt": ocr_ops.image_to_txt,
    "image_to_pptx": ocr_ops.image_to_pptx,
    "image_to_xlsx": ocr_ops.image_to_xlsx,
}


def run_conversion(ctx: ConversionContext, route: Route) -> Path:
    handler = HANDLERS.get(route.handler)
    if handler is None:
        raise ConversionError(
            f"The conversion {route.input_format.upper()} to {route.output_format.upper()} has no processing implementation."
        )
    ctx.engine_label = route.engine_label
    try:
        output = handler(ctx)
    except ConversionError:
        raise
    except Exception as exc:  # unexpected engine failure
        import logging

        logging.getLogger("smartreport.converter").exception(
            "Unexpected failure in handler %s (%s -> %s)", route.handler, route.input_format, route.output_format
        )
        raise ConversionError(
            "The conversion failed unexpectedly while processing this file. It may be damaged or use unsupported features."
        ) from exc
    if not isinstance(output, Path):
        raise ConversionError("The conversion engine did not return an output file.")
    return output
