"""End-to-end tests that exercise real conversion engines on real files."""
from __future__ import annotations

import io
import time

from app.core.config import settings
from tests.conftest import upload_and_convert, upload_file


def _download(client, headers, conv: dict) -> bytes:
    assert conv["download_url"], conv
    response = client.get(conv["download_url"], headers=headers)
    assert response.status_code == 200, response.text
    assert "attachment" in response.headers.get("content-disposition", "").lower()
    assert response.headers.get("cache-control") == "no-store"
    return response.content


def _completed(conv_response) -> dict:
    assert conv_response.status_code == 200, conv_response.text
    body = conv_response.json()
    assert body["status"] == "completed", body.get("error_message") or body
    assert body["progress"] == 100
    assert body["output_size"] and body["output_size"] > 0
    return body


def _assert_no_conversion_workdirs() -> None:
    conversions = settings.temporary_path / "conversions"
    leftovers = [p.name for p in conversions.iterdir()] if conversions.is_dir() else []
    assert leftovers == [], f"temporary conversion workdirs were not cleaned up: {leftovers}"
    profiles = [p.name for p in settings.temporary_path.glob("lo_profile_*")]
    assert profiles == [], f"temporary LibreOffice profiles were not cleaned up: {profiles}"


def test_docx_to_pdf_libreoffice_and_history(client, alice, docx_file):
    headers = alice["headers"]
    _, conv_response = upload_and_convert(client, headers, docx_file, "pdf")
    conv = _completed(conv_response)
    assert conv["input_format"] == "docx" and conv["output_format"] == "pdf"
    assert "libreoffice" in conv["engine"].lower()
    assert conv["grammar_correction_enabled"] is False
    assert conv["output_filename"] == "quarterly_report_converted.pdf"

    pdf_bytes = _download(client, headers, conv)
    assert pdf_bytes[:5] == b"%PDF-"
    import fitz

    with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
        assert doc.page_count >= 1
        text = "\n".join(page.get_text() for page in doc)
    assert "Quarterly Report" in text
    assert "Revenue" in text and "1200" in text

    history = client.get("/api/converter/history", headers=headers).json()
    assert history["total"] == 1
    assert history["items"][0]["id"] == conv["id"]
    assert history["items"][0]["download_url"] == f"/api/converter/download/{conv['id']}"

    # Deleting the record removes the output from private storage.
    delete = client.delete(f"/api/converter/history/{conv['id']}", headers=headers)
    assert delete.status_code == 200
    assert client.get(conv["download_url"], headers=headers).status_code == 404
    assert client.get("/api/converter/history", headers=headers).json()["total"] == 0


def test_docx_to_txt_extracts_paragraphs_and_table_cells(client, alice, docx_file):
    headers = alice["headers"]
    _, conv_response = upload_and_convert(client, headers, docx_file, "txt")
    conv = _completed(conv_response)
    assert conv["input_format"] == "docx" and conv["output_format"] == "txt"
    assert conv["engine"] == "python-docx"
    assert conv["ocr_used"] is False
    assert conv["output_filename"] == "quarterly_report_converted.txt"
    text = _download(client, headers, conv).decode("utf-8")
    # Body content is preserved as real UTF-8 text, not a placeholder.
    assert "Quarterly Report" in text
    assert "This report summarises the sales performance for the quarter." in text
    assert "Highlights" in text
    assert "Revenue grew steadily across all regions." in text
    assert "Customer retention remained strong." in text
    # Table structure is flattened, but the actual cell values are not lost.
    assert "Region\tRevenue" in text
    assert "North\t1200" in text
    assert "South\t900" in text
    assert not any(marker in text for marker in (".~lock", "smartreport-ready"))
    _assert_no_conversion_workdirs()


def test_txt_to_docx_via_libreoffice(client, alice, txt_file):
    headers = alice["headers"]
    _, conv_response = upload_and_convert(client, headers, txt_file, "docx")
    conv = _completed(conv_response)
    content = _download(client, headers, conv)
    from docx import Document

    doc = Document(io.BytesIO(content))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "Meeting Notes" in text
    assert "Budget figures" in text


def test_pptx_to_pdf_and_txt(client, alice, pptx_file):
    headers = alice["headers"]
    _, pdf_response = upload_and_convert(client, headers, pptx_file, "pdf")
    pdf_conv = _completed(pdf_response)
    pdf_bytes = _download(client, headers, pdf_conv)
    assert pdf_bytes[:5] == b"%PDF-"
    assert pdf_conv["output_size"] > 1000
    import fitz

    with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
        assert doc.page_count >= 1
        pdf_text = "\n".join(page.get_text() for page in doc)
    assert "SmartReport AI Launch Plan" in pdf_text
    assert "Key Milestones" in pdf_text

    _, txt_response = upload_and_convert(client, headers, pptx_file, "txt")
    txt_conv = _completed(txt_response)
    assert txt_conv["engine"] == "python-pptx"
    text = _download(client, headers, txt_conv).decode("utf-8")
    assert "SmartReport AI Launch Plan" in text
    assert "Key Milestones" in text
    assert "Launch the checklist manager" in text
    assert "Questions and discussion" in text


def test_xlsx_to_pdf_libreoffice(client, alice, xlsx_file):
    headers = alice["headers"]
    _, conv_response = upload_and_convert(client, headers, xlsx_file, "pdf")
    conv = _completed(conv_response)
    assert conv["input_format"] == "xlsx" and conv["output_format"] == "pdf"
    assert "libreoffice" in conv["engine"].lower()
    assert conv["output_filename"] == "budget_converted.pdf"
    pdf_bytes = _download(client, headers, conv)
    assert pdf_bytes[:5] == b"%PDF-"
    import fitz

    with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
        assert doc.page_count >= 1
        pdf_text = "\n".join(page.get_text() for page in doc)
    assert "Item" in pdf_text and "Quantity" in pdf_text
    assert "Laptops" in pdf_text and "Monitors" in pdf_text and "Desks" in pdf_text
    _assert_no_conversion_workdirs()


def test_xlsx_to_csv_exports_values_and_formula_fallback(client, alice, xlsx_file):
    headers = alice["headers"]
    _, conv_response = upload_and_convert(client, headers, xlsx_file, "csv")
    conv = _completed(conv_response)
    text = _download(client, headers, conv).decode("utf-8")
    lines = [line for line in text.splitlines() if line.strip()]
    assert lines[0] == "Item,Quantity,Unit Price,Total"
    assert lines[1].startswith("Laptops,10,1200,")
    # openpyxl-written formulas have no cached result, so the formula text is exported and disclosed.
    assert "=B2*C2" in text
    assert conv["warning_message"] and "formula" in conv["warning_message"].lower()


def test_csv_to_xlsx_types_and_formula_injection_guard(client, alice, csv_file):
    headers = alice["headers"]
    upload = upload_file(client, headers, csv_file, mime="text/csv")
    assert upload.status_code == 201, upload.text
    upload_id = upload.json()["upload_id"]
    convert = client.post(
        "/api/converter/convert",
        headers=headers,
        json={"upload_id": upload_id, "output_format": "xlsx"},
    )
    assert convert.status_code == 201
    conv = _completed(client.get(f"/api/converter/status/{convert.json()['id']}", headers=headers))
    content = _download(client, headers, conv)

    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(content))
    ws = wb.active
    assert ws["A1"].value == "Product"
    assert ws["A2"].value == "Widget A"
    assert ws["B2"].value == 120 and isinstance(ws["B2"].value, (int, float))
    assert ws["C2"].value == pytest_approx(19.99)
    # Leading-zero identifier is preserved as text, not turned into the number 42.
    assert ws["D2"].value == "0042"
    assert ws["D2"].data_type == "s"

    # A CSV cell that looks like a formula must stay inert text.
    evil_csv = b"Name,Value\nTotal,=SUM(A1:A2)\nCommand,+cmd|' /C calc'!A0\n"
    upload2 = client.post(
        "/api/converter/upload",
        headers=headers,
        files={"file": ("inject.csv", evil_csv, "text/csv")},
    )
    assert upload2.status_code == 201, upload2.text
    convert2 = client.post(
        "/api/converter/convert",
        headers=headers,
        json={"upload_id": upload2.json()["upload_id"], "output_format": "xlsx"},
    )
    assert convert2.status_code == 201
    conv2 = _completed(client.get(f"/api/converter/status/{convert2.json()['id']}", headers=headers))
    wb2 = load_workbook(io.BytesIO(_download(client, headers, conv2)))
    ws2 = wb2.active
    assert ws2["B2"].value == "=SUM(A1:A2)"
    assert ws2["B2"].data_type == "s"
    assert ws2["B3"].value == "+cmd|' /C calc'!A0"
    assert ws2["B3"].data_type == "s"


def pytest_approx(value):
    import pytest

    return pytest.approx(value, rel=1e-6)


def test_pdf_text_to_docx_and_txt(client, alice, pdf_text_file):
    headers = alice["headers"]
    _, docx_response = upload_and_convert(client, headers, pdf_text_file, "docx")
    docx_conv = _completed(docx_response)
    assert docx_conv["engine"].startswith("PyMuPDF")
    from docx import Document

    doc = Document(io.BytesIO(_download(client, headers, docx_conv)))
    all_text = "\n".join(p.text for p in doc.paragraphs)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                all_text += "\n" + cell.text
    assert "Project Brief" in all_text
    assert "SmartReport AI converts documents" in all_text
    assert "Second page content" in all_text
    # The first (largest) text block became a heading.
    heading_texts = [p.text for p in doc.paragraphs if p.style.name.startswith("Heading")]
    assert any("Project Brief" in h for h in heading_texts)

    _, txt_response = upload_and_convert(client, headers, pdf_text_file, "txt")
    txt_conv = _completed(txt_response)
    text = _download(client, headers, txt_conv).decode("utf-8")
    assert "Project Brief" in text
    assert "It also extracts text and tables from images using OCR." in text
    assert "Second page content for multi-page handling." in text


def test_pdf_table_to_xlsx_and_text_pdf_fails_honestly(client, alice, pdf_table_file, pdf_text_file):
    headers = alice["headers"]
    _, xlsx_response = upload_and_convert(client, headers, pdf_table_file, "xlsx")
    conv = _completed(xlsx_response)
    assert "table" in conv["warning_message"].lower()

    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(_download(client, headers, conv)))
    assert wb.sheetnames == ["P1 Table 1"]
    ws = wb.active
    assert [ws.cell(row=1, column=c).value for c in range(1, 4)] == ["Region", "Q1", "Q2"]
    assert ws["A2"].value == "North"
    assert ws["B2"].value == 120
    assert ws["C4"].value == 95

    # A PDF without ruled tables must fail with a clear explanation, not produce an empty workbook.
    _, failed = upload_and_convert(client, headers, pdf_text_file, "xlsx")
    assert failed.status_code == 200
    failed = failed.json()
    assert failed["status"] == "failed"
    assert "no tables" in failed["error_message"].lower()
    assert failed["download_url"] is None


def test_pdf_to_image_single_and_multi_page(client, alice, single_pdf_file, pdf_text_file):
    headers = alice["headers"]
    _, conv_response = upload_and_convert(client, headers, single_pdf_file, "png")
    conv = _completed(conv_response)
    png_bytes = _download(client, headers, conv)
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"

    from PIL import Image

    with Image.open(io.BytesIO(png_bytes)) as img:
        assert img.format == "PNG"
        assert img.width > 500 and img.height > 700

    _, jpg_response = upload_and_convert(client, headers, single_pdf_file, "jpg")
    jpg_bytes = _download(client, headers, _completed(jpg_response))
    assert jpg_bytes[:3] == b"\xff\xd8\xff"
    with Image.open(io.BytesIO(jpg_bytes)) as img:
        assert img.format == "JPEG"
        assert img.width > 500 and img.height > 700

    _, webp_response = upload_and_convert(client, headers, single_pdf_file, "webp")
    webp_bytes = _download(client, headers, _completed(webp_response))
    assert webp_bytes[:4] == b"RIFF" and webp_bytes[8:12] == b"WEBP"
    with Image.open(io.BytesIO(webp_bytes)) as img:
        assert img.format == "WEBP"
        assert img.width > 500 and img.height > 700

    # Multi-page PDFs are honestly rejected for image output.
    _, failed = upload_and_convert(client, headers, pdf_text_file, "jpg")
    body = failed.json()
    assert body["status"] == "failed"
    assert "single-page" in body["error_message"].lower()
    assert body["download_url"] is None


def test_image_conversions_without_ocr(client, alice, image_text_file):
    headers = alice["headers"]
    _, jpg_response = upload_and_convert(client, headers, image_text_file, "jpg")
    jpg_conv = _completed(jpg_response)
    assert jpg_conv["ocr_used"] is False
    jpg_bytes = _download(client, headers, jpg_conv)
    assert jpg_bytes[:3] == b"\xff\xd8\xff"

    _, webp_response = upload_and_convert(client, headers, image_text_file, "webp")
    webp_conv = _completed(webp_response)
    webp_bytes = _download(client, headers, webp_conv)
    assert webp_bytes[:4] == b"RIFF" and webp_bytes[8:12] == b"WEBP"

    _, pdf_response = upload_and_convert(client, headers, image_text_file, "pdf")
    pdf_conv = _completed(pdf_response)
    pdf_bytes = _download(client, headers, pdf_conv)
    assert pdf_bytes[:5] == b"%PDF-"
    import fitz

    with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
        assert doc.page_count == 1
        assert len(doc[0].get_images(full=True)) == 1
        # Original-image PDF: raster page only, no searchable text layer.
        assert doc[0].get_text().strip() == ""


def test_image_ocr_to_txt_docx_and_pptx(client, alice, image_text_file):
    headers = alice["headers"]

    _, txt_response = upload_and_convert(client, headers, image_text_file, "txt")
    txt_conv = _completed(txt_response)
    assert txt_conv["ocr_used"] is True
    text = _download(client, headers, txt_conv).decode("utf-8")
    lowered = text.lower()
    assert "project" in lowered and "status report" in lowered
    assert "milestones" in lowered and "budget" in lowered
    assert "friday" in lowered

    _, docx_response = upload_and_convert(client, headers, image_text_file, "docx")
    docx_conv = _completed(docx_response)
    assert docx_conv["ocr_used"] is True
    from docx import Document

    doc = Document(io.BytesIO(_download(client, headers, docx_conv)))
    docx_text = "\n".join(p.text for p in doc.paragraphs).lower()
    assert "project" in docx_text and "milestones" in docx_text

    _, pptx_response = upload_and_convert(client, headers, image_text_file, "pptx")
    pptx_conv = _completed(pptx_response)
    assert pptx_conv["ocr_used"] is True
    from pptx import Presentation

    prs = Presentation(io.BytesIO(_download(client, headers, pptx_conv)))
    assert len(prs.slides) >= 1
    slide_text = " ".join(
        shape.text_frame.text
        for slide in prs.slides
        for shape in slide.shapes
        if shape.has_text_frame
    ).lower()
    assert "project" in slide_text
    assert "milestones" in slide_text


def test_table_image_to_xlsx_produces_real_cells(client, alice, image_table_file):
    headers = alice["headers"]
    _, conv_response = upload_and_convert(client, headers, image_table_file, "xlsx")
    conv = _completed(conv_response)
    assert conv["ocr_used"] is True

    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(_download(client, headers, conv)))
    assert wb.sheetnames == ["Table 1"]
    ws = wb.active
    # Real cells, not an embedded picture.
    assert len(getattr(ws, "_images", [])) == 0
    assert ws["A1"].value == "Product"
    assert ws["B1"].value == "Units"
    assert ws["C1"].value == "Revenue"
    assert "Widget" in str(ws["A2"].value)
    assert ws["B2"].value == 120
    assert ws["C2"].value == 2400
    assert "Widget" in str(ws["A3"].value)
    assert ws["B3"].value == 85
    assert ws["C3"].value == 1700
    assert ws["B4"].value == 40
    assert ws["C4"].value == 3600
    non_empty = sum(1 for row in ws.iter_rows() for cell in row if cell.value not in (None, ""))
    assert non_empty >= 11


def test_image_without_text_fails_honestly(client, alice, fixtures_dir, image_text_file):
    from PIL import Image

    blank = fixtures_dir / "blank.png"
    Image.new("RGB", (600, 400), "white").save(blank)
    headers = alice["headers"]
    _, failed = upload_and_convert(client, headers, blank, "txt")
    body = failed.json()
    assert body["status"] == "failed"
    assert "no readable text" in body["error_message"].lower()
    assert body["download_url"] is None

    # An image with text but no table cannot become a spreadsheet.
    _, failed_xlsx = upload_and_convert(client, headers, image_text_file, "xlsx")
    xlsx_body = failed_xlsx.json()
    assert xlsx_body["status"] == "failed"
    assert "no table" in xlsx_body["error_message"].lower()
    assert xlsx_body["download_url"] is None
