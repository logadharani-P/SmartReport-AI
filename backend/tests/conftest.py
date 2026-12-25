"""Shared pytest fixtures for the SmartReport AI backend test-suite.

The suite runs against a real PostgreSQL database (``smartreport_test``) and
real processing engines (LibreOffice, PyMuPDF, OpenCV/RapidOCR, and local Ollama
when reachable). No processing engine is mocked.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

RUNTIME_DIR = BACKEND_DIR / "tests" / ".runtime"
FIXTURES_DIR = RUNTIME_DIR / "fixtures"


def _force_rmtree(path: Path) -> None:
    """Delete a test directory tree even when read-only bits were copied in."""
    import os as _os
    import shutil as _shutil

    for root, dirs, files in _os.walk(path, topdown=False, onerror=lambda *_: None):
        for entry in (*files, *dirs):
            try:
                _os.chmod(Path(root) / entry, _os.stat(Path(root) / entry).st_mode | 0o200)
            except OSError:
                pass
    try:
        _os.chmod(path, _os.stat(path).st_mode | 0o200)
    except OSError:
        pass
    _shutil.rmtree(path, ignore_errors=True)


if RUNTIME_DIR.exists():
    _force_rmtree(RUNTIME_DIR)
(RUNTIME_DIR / "uploads").mkdir(parents=True, exist_ok=True)
(RUNTIME_DIR / "temporary").mkdir(parents=True, exist_ok=True)
FIXTURES_DIR.mkdir(parents=True, exist_ok=True)

# Environment MUST be configured before importing any `app.*` module, because
# settings and the SQLAlchemy engine are created at import time.
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://postgres:postgres@127.0.0.1:55432/smartreport_test"
)
os.environ["UPLOADS_DIR"] = str(RUNTIME_DIR / "uploads")
os.environ["TEMPORARY_DIR"] = str(RUNTIME_DIR / "temporary")
os.environ["RATE_LIMIT_ENABLED"] = "false"
os.environ["CLAMAV_ENABLED"] = "false"
os.environ["ENVIRONMENT"] = "development"
os.environ["LLM_ENABLED"] = "true"
os.environ["LLM_BASE_URL"] = os.environ.get("TEST_LLM_BASE_URL", "http://127.0.0.1:11434/v1")
os.environ["LLM_API_KEY"] = os.environ.get("TEST_LLM_API_KEY", "ollama")
os.environ["LLM_MODEL"] = os.environ.get("TEST_LLM_MODEL", "llama3.2:3b")
os.environ["OCR_ENGINE"] = os.environ.get("TEST_OCR_ENGINE", "auto")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.rate_limit import limiter  # noqa: E402
from app.database.base import Base  # noqa: E402
from app.database.session import engine  # noqa: E402
from app.main import create_app  # noqa: E402
from app.storage.vault import clear_key_cache  # noqa: E402
import app.models  # noqa: E402,F401  (register all ORM tables)

TABLES = (
    "checklist_tasks, checklists, conversion_history, conversion_uploads, "
    "stored_files, storage_folders, vault_settings, users"
)


# --------------------------------------------------------------------------- database / app


@pytest.fixture(scope="session", autouse=True)
def _prepare_database():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


@pytest.fixture(scope="session")
def fastapi_app():
    return create_app()


def _clean_runtime_dirs() -> None:
    uploads = RUNTIME_DIR / "uploads"
    _force_rmtree(uploads)
    uploads.mkdir(parents=True, exist_ok=True)
    temporary = RUNTIME_DIR / "temporary"
    temporary.mkdir(parents=True, exist_ok=True)
    for child in temporary.iterdir():
        # The LibreOffice warm-up profile cache is built from an app-generated
        # sample and holds no user data, so it can safely persist across tests.
        if child.name == "lo_warm_profile":
            continue
        if child.is_dir():
            _force_rmtree(child)
        else:
            child.unlink(missing_ok=True)


@pytest.fixture(autouse=True)
def _isolate_state():
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE TABLE {TABLES} RESTART IDENTITY CASCADE"))
    clear_key_cache()
    limiter.reset()
    _clean_runtime_dirs()
    yield
    clear_key_cache()
    limiter.reset()


@pytest.fixture()
def client(fastapi_app):
    with TestClient(fastapi_app) as test_client:
        yield test_client


@pytest.fixture()
def make_user(client):
    """Register a user and return auth info. Uses Bearer tokens for determinism."""

    def _make(email: str = "alice@example.com", password: str = "Passw0rd123", full_name: str = "Alice Tester"):
        response = client.post(
            "/api/auth/register",
            json={"full_name": full_name, "email": email, "password": password, "confirm_password": password},
        )
        assert response.status_code == 201, response.text
        body = response.json()
        return {
            "user": body["user"],
            "token": body["access_token"],
            "headers": {"Authorization": f"Bearer {body['access_token']}"},
            "email": email,
            "password": password,
        }

    return _make


@pytest.fixture()
def alice(make_user):
    return make_user("alice@example.com")


@pytest.fixture()
def bob(make_user):
    return make_user("bob@example.com", full_name="Bob Tester")


# --------------------------------------------------------------------------- conversion helpers


def upload_file(client, headers, path: Path, *, filename: str | None = None, mime: str = "application/octet-stream"):
    with path.open("rb") as handle:
        return client.post(
            "/api/converter/upload",
            headers=headers,
            files={"file": (filename or path.name, handle, mime)},
        )


def upload_and_convert(client, headers, path: Path, output_format: str, grammar: bool = False, **kwargs):
    upload = upload_file(client, headers, path, **kwargs)
    assert upload.status_code == 201, f"upload failed: {upload.status_code} {upload.text}"
    upload_id = upload.json()["upload_id"]
    convert = client.post(
        "/api/converter/convert",
        headers=headers,
        json={"upload_id": upload_id, "output_format": output_format, "grammar_correction": grammar},
    )
    if convert.status_code != 201:
        return upload, convert
    # The POST returns the queued record; TestClient runs the background job before
    # returning, so fetch the final persisted state from the status endpoint.
    final = client.get(f"/api/converter/status/{convert.json()['id']}", headers=headers)
    return upload, final


# --------------------------------------------------------------------------- fixtures: real files


def _font(size: int):
    from PIL import ImageFont

    candidates = [
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
    ]
    for candidate in candidates:
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # pragma: no cover - old Pillow
        return ImageFont.load_default()


@pytest.fixture(scope="session")
def fixtures_dir() -> Path:
    return FIXTURES_DIR


@pytest.fixture(scope="session")
def docx_file(fixtures_dir) -> Path:
    from docx import Document

    path = fixtures_dir / "quarterly_report.docx"
    doc = Document()
    doc.add_heading("Quarterly Report", level=1)
    doc.add_paragraph("This report summarises the sales performance for the quarter.")
    doc.add_heading("Highlights", level=2)
    doc.add_paragraph("Revenue grew steadily across all regions.", style="List Bullet")
    doc.add_paragraph("Customer retention remained strong.", style="List Bullet")
    table = doc.add_table(rows=3, cols=2)
    table.style = "Table Grid"
    headers = ["Region", "Revenue"]
    values = [("North", "1200"), ("South", "900")]
    for idx, header in enumerate(headers):
        table.cell(0, idx).text = header
    for r, (region, revenue) in enumerate(values, start=1):
        table.cell(r, 0).text = region
        table.cell(r, 1).text = revenue
    doc.save(str(path))
    return path


@pytest.fixture(scope="session")
def txt_file(fixtures_dir) -> Path:
    path = fixtures_dir / "meeting_notes.txt"
    path.write_text(
        "Meeting Notes\n\n"
        "The team reviewed the project timeline and agreed on the next steps.\n\n"
        "Budget figures: 25 laptops and 3 servers were approved.\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture(scope="session")
def grammar_txt_file(fixtures_dir) -> Path:
    path = fixtures_dir / "grammar_input.txt"
    path.write_text(
        "The team have finish the report and they was very happy with the result. "
        "The report contain 25 pages and 3 charts. She don't think the clients was ready.\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture(scope="session")
def csv_file(fixtures_dir) -> Path:
    path = fixtures_dir / "sales.csv"
    path.write_text(
        "Product,Units,Price,Code\nWidget A,120,19.99,0042\nWidget B,85,24.50,0043\nService C,40,90.00,0044\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture(scope="session")
def xlsx_file(fixtures_dir) -> Path:
    from openpyxl import Workbook

    path = fixtures_dir / "budget.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Budget"
    ws.append(["Item", "Quantity", "Unit Price", "Total"])
    ws.append(["Laptops", 10, 1200, "=B2*C2"])
    ws.append(["Monitors", 15, 300, "=B3*C3"])
    ws.append(["Desks", 8, 450, "=B4*C4"])
    wb.save(str(path))
    return path


@pytest.fixture(scope="session")
def pptx_file(fixtures_dir) -> Path:
    from pptx import Presentation
    from pptx.util import Inches

    path = fixtures_dir / "pitch_deck.pptx"
    prs = Presentation()
    slide1 = prs.slides.add_slide(prs.slide_layouts[0])
    slide1.shapes.title.text = "SmartReport AI Launch Plan"
    slide1.placeholders[1].text = "Prepared by the Product Team"
    slide2 = prs.slides.add_slide(prs.slide_layouts[1])
    slide2.shapes.title.text = "Key Milestones"
    body = slide2.placeholders[1].text_frame
    body.text = "Finish the converter module"
    for line in ("Launch the checklist manager", "Enable encrypted storage"):
        para = body.add_paragraph()
        para.text = line
        para.level = 0
    slide3 = prs.slides.add_slide(prs.slide_layouts[6])
    box = slide3.shapes.add_textbox(Inches(1), Inches(1), Inches(8), Inches(2))
    box.text_frame.text = "Questions and discussion"
    prs.save(str(path))
    return path


@pytest.fixture(scope="session")
def pdf_text_file(fixtures_dir) -> Path:
    import fitz

    path = fixtures_dir / "project_brief.pdf"
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 80), "Project Brief", fontsize=20, fontname="hebo")
    page.insert_text(
        (72, 120),
        "SmartReport AI converts documents between common office formats.",
        fontsize=12,
        fontname="helv",
    )
    page.insert_text(
        (72, 142),
        "It also extracts text and tables from images using OCR.",
        fontsize=12,
        fontname="helv",
    )
    doc.new_page(width=595, height=842).insert_text(
        (72, 90), "Second page content for multi-page handling.", fontsize=12, fontname="helv"
    )
    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture(scope="session")
def single_pdf_file(fixtures_dir) -> Path:
    import fitz

    path = fixtures_dir / "single_page.pdf"
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 80), "Single Page Document", fontsize=20, fontname="hebo")
    page.insert_text((72, 120), "This PDF has exactly one page and can be rasterised.", fontsize=12, fontname="helv")
    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture(scope="session")
def pdf_table_file(fixtures_dir) -> Path:
    import fitz

    path = fixtures_dir / "sales_table.pdf"
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 72), "Quarterly Sales Report", fontsize=18, fontname="hebo")
    page.insert_text(
        (72, 96), "This document contains a ruled table and a short summary paragraph.", fontsize=11, fontname="helv"
    )
    rows = [["Region", "Q1", "Q2"], ["North", "120", "140"], ["South", "90", "110"], ["East", "75", "95"]]
    x0, y0, col_w, row_h = 72, 130, 150, 28
    for r in range(len(rows) + 1):
        page.draw_line((x0, y0 + r * row_h), (x0 + col_w * 3, y0 + r * row_h), color=(0, 0, 0), width=1)
    for c in range(4):
        page.draw_line((x0 + c * col_w, y0), (x0 + c * col_w, y0 + row_h * len(rows)), color=(0, 0, 0), width=1)
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            page.insert_text((x0 + c * col_w + 6, y0 + r * row_h + 19), value, fontsize=11, fontname="helv")
    page.insert_text((72, 300), "The table above shows sales by region for the first two quarters.", fontsize=11, fontname="helv")
    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture(scope="session")
def image_text_file(fixtures_dir) -> Path:
    from PIL import Image, ImageDraw

    path = fixtures_dir / "status_report.png"
    img = Image.new("RGB", (1200, 380), "white")
    draw = ImageDraw.Draw(img)
    draw.text((60, 40), "Project Status Report", fill="black", font=_font(44))
    draw.text((60, 140), "The team has completed the first phase of the project.", fill="black", font=_font(28))
    draw.text((60, 200), "All milestones were delivered on time and within budget.", fill="black", font=_font(28))
    draw.text((60, 260), "Next review meeting is scheduled for Friday.", fill="black", font=_font(28))
    img.save(path)
    return path


@pytest.fixture(scope="session")
def image_table_file(fixtures_dir) -> Path:
    from PIL import Image, ImageDraw

    path = fixtures_dir / "product_table.png"
    img = Image.new("RGB", (960, 420), "white")
    draw = ImageDraw.Draw(img)
    rows = [
        ["Product", "Units", "Revenue"],
        ["Widget A", "120", "2400"],
        ["Widget B", "85", "1700"],
        ["Service C", "40", "3600"],
    ]
    gx, gy, cw, ch, lw = 50, 60, 280, 74, 3
    for r in range(len(rows) + 1):
        draw.line([(gx, gy + r * ch), (gx + cw * 3, gy + r * ch)], fill="black", width=lw)
    for c in range(4):
        draw.line([(gx + c * cw, gy), (gx + c * cw, gy + ch * len(rows))], fill="black", width=lw)
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            draw.text((gx + c * cw + 18, gy + r * ch + 22), value, fill="black", font=_font(32 if r == 0 else 28))
    img.save(path)
    return path


@pytest.fixture(scope="session")
def corrupt_pdf_file(fixtures_dir) -> Path:
    path = fixtures_dir / "corrupt.pdf"
    path.write_bytes(b"%PDF-1.7\nthis is not a real pdf body at all\n")
    return path


@pytest.fixture(scope="session")
def unsupported_file(fixtures_dir) -> Path:
    path = fixtures_dir / "program.exe"
    path.write_bytes(b"MZ\x90\x00\x03\x00\x00\x00not allowed")
    return path


@pytest.fixture(scope="session")
def docx_bytes(docx_file) -> bytes:
    return docx_file.read_bytes()


@pytest.fixture(scope="session")
def pdf_text_bytes(pdf_text_file) -> bytes:
    return pdf_text_file.read_bytes()


@pytest.fixture(scope="session")
def sample_grammar_check():
    """Return (available, reason) for the configured grammar LLM."""
    from app.services.grammar import grammar_service

    return grammar_service.availability()
