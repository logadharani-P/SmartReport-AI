"""AI grammar correction tests against the configured real LLM endpoint."""
from __future__ import annotations

import io

import pytest

from tests.conftest import upload_and_convert, upload_file


def _require_llm(state):
    available, reason = state
    if not available:
        pytest.skip(f"Grammar LLM is not available: {reason}")


def _completed(response) -> dict:
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "completed", body.get("error_message") or body
    return body


def test_grammar_corrects_document_text_via_real_llm(client, alice, grammar_txt_file, sample_grammar_check):
    _require_llm(sample_grammar_check)
    headers = alice["headers"]
    _, conv_response = upload_and_convert(client, headers, grammar_txt_file, "docx", grammar=True)
    conv = _completed(conv_response)
    assert conv["grammar_correction_enabled"] is True
    assert conv["engine"] and "libreoffice" in conv["engine"].lower()

    download = client.get(conv["download_url"], headers=headers)
    assert download.status_code == 200
    from docx import Document

    doc = Document(io.BytesIO(download.content))
    corrected = "\n".join(p.text for p in doc.paragraphs)
    original = grammar_txt_file.read_text(encoding="utf-8")

    assert corrected.strip() != original.strip(), "The LLM returned the input unchanged"
    lowered = corrected.lower()
    # The specific errors in the input should be gone.
    assert "have finish " not in lowered
    assert "they was" not in lowered
    assert "she don't" not in lowered.replace("’", "'").replace("‘", "'")
    # Numbers must survive grammar correction untouched.
    assert "25" in corrected and "3" in corrected
    assert "report" in lowered


def test_grammar_preserves_xlsx_formulas_and_numbers(client, alice, sample_grammar_check):
    _require_llm(sample_grammar_check)
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Notes"
    ws["A1"] = "The report was wrote by the team and they was very happy."
    ws["B1"] = 1234.5
    ws["C1"] = "=B1*2"
    ws["A2"] = "Quarterly results"
    ws["B2"] = 42
    buffer = io.BytesIO()
    wb.save(buffer)

    headers = alice["headers"]
    upload = client.post(
        "/api/converter/upload",
        headers=headers,
        files={
            "file": (
                "grammar_sheet.xlsx",
                buffer.getvalue(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert upload.status_code == 201, upload.text
    convert = client.post(
        "/api/converter/convert",
        headers=headers,
        json={"upload_id": upload.json()["upload_id"], "output_format": "csv", "grammar_correction": True},
    )
    assert convert.status_code == 201, convert.text
    conv = _completed(client.get(f"/api/converter/status/{convert.json()['id']}", headers=headers))
    csv_text = client.get(conv["download_url"], headers=headers).content.decode("utf-8")
    first_cell = csv_text.splitlines()[0].split(",")[0].strip('"')
    assert first_cell.strip() != "The report was wrote by the team and they was very happy."
    assert "was wrote" not in first_cell.lower()
    # Numbers and formulas are never sent through the grammar model or rewritten.
    assert "1234.5" in csv_text
    assert "=B1*2" in csv_text
    # Warnings explain what the correction touched and the formula fallback.
    warning = conv["warning_message"].lower()
    assert "grammar correction" in warning
    assert "openpyxl" in warning


def test_grammar_is_rejected_when_llm_disabled(client, alice, txt_file, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "llm_enabled", False)
    upload = upload_file(client, alice["headers"], txt_file)
    upload_id = upload.json()["upload_id"]
    response = client.post(
        "/api/converter/convert",
        headers=alice["headers"],
        json={"upload_id": upload_id, "output_format": "docx", "grammar_correction": True},
    )
    assert response.status_code in (400, 503)
    assert "grammar" in response.json()["detail"].lower() or "ai" in response.json()["detail"].lower()
    # The upload was not consumed into a broken conversion record.
    history = client.get("/api/converter/history", headers=alice["headers"]).json()
    assert history["total"] == 0
