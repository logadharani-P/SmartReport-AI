"""Regression tests for adaptive OCR preprocessing, confidence metadata,
grammar data protection and the inline review workflow.

All OCR/table/images tests run the real RapidOCR/OpenCV pipeline on the
deterministic rendered samples under ``tests/samples/ocr`` (not the user's
original scans); synthetic metadata tests cover review/regeneration edge cases.
"""
from __future__ import annotations

import io
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from app.converters.common import ConversionContext
from app.converters.ocr_ops import (
    _correct_blocks,
    _correct_tables,
    _docx_layout,
    _grid_only_prepared,
    _render_docx,
    _write_xlsx_workbook,
)
from app.core.config import settings
from app.ocr.engine import OCRLine, ocr_manager
from app.ocr.layout import TextBlock, build_layout_elements, detect_unlabeled_regions, reading_order
from app.ocr.metadata import (
    apply_cell_edits,
    build_ocr_metadata,
    metadata_to_blocks,
    metadata_to_table,
    public_ocr_metadata,
    table_to_metadata,
)
from app.ocr.preprocess import _detect_orientation, _detect_page_quad, load_image_rgb, prepare_image_for_ocr
from app.ocr.searchable_pdf import build_searchable_pdf
from app.ocr.tables import (
    ExtractedTable,
    detect_table_grids,
    extract_grid_table,
    table_from_ocr_lines,
)
from app.converters import ocr_ops
from app.services.grammar import (
    grammar_service,
    is_correctable_text,
    protected_tokens_preserved,
)
from app.services.ocr_review import regenerate_ocr_output
from tests.conftest import upload_and_convert
from tests.ocr_eval import EXPECTED_TABLES, EXPECTED_TEXT, table_metrics, text_metrics
from tests.ocr_samples import SAMPLES_DIR, _sans as sample_font

ALLOWED_STRATEGIES = {"clean", "enhanced", "adaptive_binary"}
TEXT_SAMPLE_SUFFIX = {
    "clear_printed": "png",
    "low_resolution": "jpg",
    "skewed_document": "jpg",
    "handwritten_note": "png",
}


def _sample(name: str) -> Path:
    if name in EXPECTED_TEXT:
        suffix = TEXT_SAMPLE_SUFFIX[name]
    else:
        suffix = "png"
    path = SAMPLES_DIR / f"{name}.{suffix}"
    assert path.is_file(), f"missing OCR regression sample: {path}"
    return path


# --------------------------------------------------------------------------- preprocessing


def test_preprocessing_preserves_original_and_maps_coordinates():
    img = Image.new("RGB", (520, 220), "white")
    draw = ImageDraw.Draw(img)
    font_path = Path(r"C:\Windows\Fonts\arial.ttf")
    font = ImageFont.truetype(str(font_path), 44) if font_path.exists() else ImageFont.load_default()
    draw.text((30, 70), "Invoice 4821", fill="black", font=font)
    original = np.asarray(img, dtype=np.uint8).copy()
    original_copy = original.copy()

    prepared = prepare_image_for_ocr(original)

    # Original pixels are preserved unchanged alongside the transformed image.
    assert np.array_equal(prepared.original_rgb, original_copy)
    assert prepared.image_rgb is not prepared.original_rgb
    assert prepared.original_size == (520, 220)
    assert prepared.strategy in ALLOWED_STRATEGIES
    assert prepared.orientation_angle == 0
    assert prepared.upscale_factor > 1.0
    assert prepared.diagnostics["strategy"] == prepared.strategy
    assert {c["name"] for c in prepared.diagnostics["candidates"]} == ALLOWED_STRATEGIES
    assert "timings_seconds" in prepared.diagnostics

    # Coordinates map back to the original page; the transform is invertible.
    assert prepared.map_point_to_original(0.0, 0.0) == (0.0, 0.0)
    cx, cy = prepared.prepared_size[0] / 2.0, prepared.prepared_size[1] / 2.0
    ox, oy = prepared.map_point_to_original(cx, cy)
    assert abs(ox - 260.0) < 0.01 and abs(oy - 110.0) < 0.01
    mapped_box = prepared.map_box_to_original((0.0, 0.0, float(prepared.prepared_size[0]), float(prepared.prepared_size[1])))
    assert mapped_box[0] >= 0.0 and mapped_box[1] >= 0.0

    lines = ocr_manager.recognize(prepared.image_rgb)
    mapped_lines = prepared.to_original_lines(lines)
    text = " ".join(line.text for line in reading_order(lines))
    assert "Invoice" in text and "4821" in text
    assert mapped_lines and mapped_lines[0].box[0] < 520 and mapped_lines[0].box[2] > 0


def test_preprocessing_corrects_orientation_and_deskews():
    upright = load_image_rgb(_sample("clear_printed"))

    # Orientation probe picks the correct clockwise rotation for 180/90/270.
    assert _detect_orientation(cv2.rotate(upright, cv2.ROTATE_180))[0] == 180
    assert _detect_orientation(cv2.rotate(upright, cv2.ROTATE_90_COUNTERCLOCKWISE))[0] == 90
    assert _detect_orientation(cv2.rotate(upright, cv2.ROTATE_90_CLOCKWISE))[0] == 270

    rotated = cv2.rotate(upright, cv2.ROTATE_180)
    prepared = prepare_image_for_ocr(rotated)
    assert prepared.orientation_angle == 180
    assert np.array_equal(prepared.original_rgb, rotated)
    lines = reading_order(ocr_manager.recognize(prepared.image_rgb))
    text = " ".join(line.text for line in lines)
    assert "Quarterly" in text and "125000" in text
    assert prepared.map_box_to_original((0.0, 0.0, 10.0, 10.0))[0] >= 0

    skewed = prepare_image_for_ocr(load_image_rgb(_sample("skewed_document")))
    assert abs(skewed.skew_angle) >= 5.0
    assert abs(abs(skewed.skew_angle) - 9.0) <= 1.0
    skewed_text = " ".join(line.text for line in reading_order(ocr_manager.recognize(skewed.image_rgb)))
    assert "Customer" in skewed_text and "420" in skewed_text


def test_ocr_samples_regression():
    for name, expected in EXPECTED_TEXT.items():
        image = load_image_rgb(_sample(name))
        prepared = prepare_image_for_ocr(image)
        lines = reading_order(ocr_manager.recognize(prepared.image_rgb))
        text = " ".join(line.text for line in lines)
        metrics = text_metrics(expected, text, lines)

        assert metrics["word_accuracy_pct"] >= 94.0, (name, metrics, text)
        assert metrics["char_accuracy_pct"] >= 98.0, (name, metrics, text)
        assert 80.0 <= metrics["confidence_avg_pct"] <= 100.0, (name, metrics)
        assert prepared.strategy in ALLOWED_STRATEGIES
        assert prepared.orientation_angle == 0
        # Metadata exists and keeps original + prepared dimensions.
        meta = prepared.metadata()
        assert meta["strategy"] == prepared.strategy
        assert meta["input_size"] == list(prepared.original_size)
        # Spacing restoration is tracked separately from the engine text.
        for line in lines:
            assert line.text.strip()
            if line.raw_text is not None:
                assert line.raw_text.replace(" ", "") == line.text.replace(" ", "")


def test_ocr_table_samples_and_cell_confidence():
    for name, expected in EXPECTED_TABLES.items():
        image = load_image_rgb(_sample(name))
        grids = detect_table_grids(image)
        if name == "bordered_table":
            assert grids, "bordered sample must be detected via grid lines"
            table = extract_grid_table(image, grids[0])
        else:
            assert not grids, "borderless sample must not report a grid"
            prepared = prepare_image_for_ocr(image)
            lines = ocr_manager.recognize(prepared.image_rgb)
            table = table_from_ocr_lines(lines)
        assert table is not None
        metrics = table_metrics(expected, table.rows)
        assert metrics["shape_ok"] is True, (name, table.rows)
        assert metrics["cell_accuracy_pct"] >= 93.0, (name, metrics, table.rows)
        if name == "bordered_table":
            # Dates and identifiers must not be split by spacing restoration.
            assert table.rows[2][2] == "2023-11-02"
            assert table.rows[1][0] == "E1024"

        # Per-cell confidence matrix aligns with cells; empty cells have None.
        assert len(table.cell_confidences) == len(table.rows)
        measured: list[float] = []
        for r, row in enumerate(table.rows):
            assert len(table.cell_confidences[r]) == len(row)
            for c, value in enumerate(row):
                conf = table.cell_confidences[r][c]
                if value.strip():
                    assert conf is not None and 0.0 <= conf <= 1.0
                    measured.append(conf)
                else:
                    assert conf is None
        assert measured and sum(measured) / len(measured) > 0.85
        meta = table_to_metadata(table, 0, settings.ocr_min_confidence)
        expected_low = sum(1 for value in measured if value < settings.ocr_min_confidence)
        assert meta["low_confidence_cells"] == expected_low
        assert len(meta["rows"]) == len(table.rows)
        assert len(meta["confidence_matrix"]) == len(table.rows)


# --------------------------------------------------------------------------- metadata / review


def _metadata_fixture() -> dict:
    table = ExtractedTable(
        rows=[["Name", "Amount", "Notes"], ["Widget", "12.50", ""]],
        lines=[],
        source="alignment",
        bbox=(10.0, 20.0, 300.0, 120.0),
        cell_confidences=[[0.99, 0.98, None], [0.52, 0.97, None]],
        cell_ocr_texts=[["Name", "Amount", ""], ["Widget", "12.50", ""]],
        cell_engine_texts=[["Name", "Amount", ""], ["Widget", "12.50", ""]],
        cell_grammar_texts=[["Name", "Amount", None], ["Widget", "12.50", None]],
        cell_reviewed=[[False, False, False], [False, False, False]],
        cell_edited=[[False, False, False], [False, False, False]],
    )
    regions = [
        OCRLine("The invoice total is 125000.", 0.97, (5.0, 5.0, 250.0, 30.0)),
        OCRLine("Unclear note", 0.61, (5.0, 40.0, 180.0, 62.0), raw_text="Unclearnote"),
    ]
    prepared = _grid_only_prepared(np.full((120, 320, 3), 255, dtype=np.uint8))
    blocks = [
        TextBlock(kind="heading1", text="Widgets", y=0.0, x=0.0, height=20.0, confidence=0.96, ocr_text="Widgets"),
    ]
    return build_ocr_metadata(
        output_format="xlsx",
        prepared=prepared,
        regions=regions,
        tables=[table],
        blocks=blocks,
        layout=[{"kind": "block", "index": 0}, {"kind": "table", "index": 0}],
        engine_label="rapid",
        corrections={"grammar_requested": False},
        warnings=[],
        threshold=0.75,
    )


def test_ocr_metadata_flags_low_confidence_and_preserves_sources():
    metadata = _metadata_fixture()
    assert metadata["total_cells"] == 5
    assert metadata["low_confidence_cells"] == 1
    assert metadata["low_confidence_regions"] == 1
    assert metadata["total_regions"] == 2
    assert metadata["regions"][1]["low_confidence"] is True
    assert metadata["regions"][1]["confidence"] == 0.61
    assert metadata["regions"][1]["spacing_restored"] is True
    assert metadata["average_confidence"] != 1.0

    table_meta = metadata["tables"][0]
    assert table_meta["rows"][1][0]["low_confidence"] is True
    assert table_meta["rows"][0][0]["low_confidence"] is False
    # Empty cells carry no measured confidence and are not flagged.
    assert table_meta["rows"][1][2]["confidence"] is None
    assert table_meta["rows"][1][2]["low_confidence"] is False
    assert table_meta["confidence_matrix"][1][0] == 0.52

    metadata["_source_image_reference"] = "conversion_assets/1/abc_source.png"
    metadata["_source_image_mime_type"] = "image/png"
    public = public_ocr_metadata(metadata, conversion_id=7)
    assert "_source_image_reference" not in public
    assert "_source_image_mime_type" not in public
    assert public["source_image_url"] == "/api/converter/ocr-source-image/7"

    # Round-trip through stored metadata for regeneration.
    rebuilt = metadata_to_table(table_meta)
    assert rebuilt.rows == [["Name", "Amount", "Notes"], ["Widget", "12.50", ""]]
    assert rebuilt.cell_confidences[1][0] == 0.52
    blocks = metadata_to_blocks(metadata)
    assert blocks[0].text == "Widgets" and blocks[0].confidence == 0.96


def test_ocr_metadata_cell_edits_keep_original_ocr_and_confidence():
    metadata = _metadata_fixture()
    updated = apply_cell_edits(
        metadata,
        [
            {"table_index": 0, "row": 1, "column": 0, "text": "Widget Pro"},
            {"table_index": 0, "row": 1, "column": 2, "text": "Entered manually"},
        ],
    )
    assert len(updated) == 2
    cell = metadata["tables"][0]["rows"][1][0]
    assert cell["text"] == "Widget Pro"
    assert cell["ocr_text"] == "Widget"
    assert cell["engine_raw_text"] == "Widget"
    assert cell["reviewed"] is True and cell["edited"] is True
    # Editing must not inflate the measured OCR confidence or clear the flag.
    assert cell["confidence"] == 0.52
    assert cell["low_confidence"] is True
    empty_cell = metadata["tables"][0]["rows"][1][2]
    assert empty_cell["text"] == "Entered manually"
    assert empty_cell["confidence"] is None
    assert empty_cell["low_confidence"] is False
    assert empty_cell["edited"] is True
    assert metadata["review"]["edited"] is True
    assert metadata["review"]["reviewed_cells"] == 2
    assert metadata["low_confidence_cells"] == 1
    with pytest.raises(ValueError):
        apply_cell_edits(metadata, [{"table_index": 0, "row": 9, "column": 0, "text": "x"}])
    with pytest.raises(ValueError):
        apply_cell_edits(
            {"tables": []},
            [{"table_index": 0, "row": 0, "column": 0, "text": "x"}],
        )


def test_regenerate_reviewed_outputs_for_all_ocr_formats(tmp_path):
    metadata = _metadata_fixture()
    apply_cell_edits(metadata, [{"table_index": 0, "row": 1, "column": 0, "text": "Edited Widget"}])
    metadata["blocks"][0]["text"] = "Edited heading"

    xlsx_path = regenerate_ocr_output({**metadata, "output_format": "xlsx"}, "xlsx", tmp_path / "out.xlsx")
    from openpyxl import load_workbook

    ws = load_workbook(xlsx_path).active
    assert ws["A2"].value == "Edited Widget"
    assert str(ws["B2"].value) in {"12.5", "12.50"}
    assert ws["A1"].value == "Name"

    docx_path = regenerate_ocr_output(metadata, "docx", tmp_path / "out.docx")
    from docx import Document

    doc = Document(docx_path)
    docx_text = "\n".join(p.text for p in doc.paragraphs)
    assert "Edited heading" in docx_text
    assert doc.tables and doc.tables[0].cell(1, 0).text == "Edited Widget"

    pptx_path = regenerate_ocr_output(metadata, "pptx", tmp_path / "out.pptx")
    from pptx import Presentation

    prs = Presentation(pptx_path)
    slide_text = " ".join(
        shape.text_frame.text for slide in prs.slides for shape in slide.shapes if shape.has_text_frame
    )
    assert "Edited heading" in slide_text

    txt_path = regenerate_ocr_output(metadata, "txt", tmp_path / "out.txt")
    assert "Edited heading" in txt_path.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- grammar protection


@pytest.mark.parametrize(
    "value",
    [
        "125000",
        "0042-7781",
        "2024-03-15",
        "2023-1 1-02",
        "E1024",
        "e1024",
        "=SUM(A1:A4)",
        "=B1*2",
        "1234.5",
        "$1,250.00",
        "user@example.com",
        "https://example.com/report",
        "5200",
    ],
)
def test_grammar_never_marks_numeric_or_identifier_cells_correctable(value):
    assert is_correctable_text(value) is False


@pytest.mark.parametrize(
    "value",
    [
        "Payment is due within 30 days.",
        "Quarterly Operations Report",
        "The report was wrote by the team.",
        "Laptop Pro",
        "Invoice E1024 is overdue on 2024-03-15.",
    ],
)
def test_grammar_marks_natural_language_correctable(value):
    assert is_correctable_text(value) is True


def test_protected_tokens_detect_changed_data():
    original = "Invoice E1024 for 125000 is due on 2024-03-15; email ops@example.com or see =B1*2."
    assert protected_tokens_preserved(original, original.replace("is due", "was due")) is True
    assert protected_tokens_preserved(original, original.replace("125000", "125001")) is False
    assert protected_tokens_preserved(original, original.replace("E1024", "E1025")) is False
    assert protected_tokens_preserved(original, original.replace("2024-03-15", "2024-03-16")) is False
    assert protected_tokens_preserved(original, original.replace("ops@example.com", "ops@example.org")) is False
    assert protected_tokens_preserved(original, original.replace("=B1*2", "=B1*3")) is False


def test_grammar_correct_texts_falls_back_when_protected_token_changes(monkeypatch):
    def fake_batch(batch: list[str]) -> list[str]:
        fixed: list[str] = []
        for text in batch:
            if "125000" in text:
                fixed.append(text.replace("125000", "125100"))
            else:
                fixed.append("She doesn't like it.")
        return fixed

    monkeypatch.setattr(grammar_service, "availability", lambda: (True, None))
    monkeypatch.setattr(grammar_service, "_correct_batch", fake_batch)

    originals = ["Invoice 125000 is overdue.", "She don't like it."]
    corrected = grammar_service.correct_texts(originals, label="test")
    assert corrected[0] == originals[0], "a changed number must reject the rewrite"
    assert corrected[1] == "She doesn't like it."


def test_grammar_correct_tables_never_receives_data_cells(monkeypatch, tmp_path):
    captured: list[list[str]] = []

    def fake_correct_texts(texts: list[str], *, label: str = "document") -> list[str]:
        captured.append(list(texts))
        return [text.replace("wrote", "written") for text in texts]

    monkeypatch.setattr(ocr_ops.grammar_service, "correct_texts", fake_correct_texts)
    table = ExtractedTable(
        rows=[
            ["Employee", "E1024", "2024-03-15", "=B1*2", "5200"],
            ["The report was wrote badly.", "125000", "0042-7781", "Finance", "x"],
        ],
        cell_confidences=[[0.99] * 5, [0.99] * 5],
    )
    table.ensure_metadata()
    ctx = ConversionContext(
        source_path=tmp_path / "source.png",
        src_format="png",
        dst_format="xlsx",
        workdir=tmp_path,
        grammar=True,
    )
    info = _correct_tables(ctx, [table])
    assert captured == [["Employee", "The report was wrote badly.", "Finance"]]
    sent = {text for batch in captured for text in batch}
    for protected in ("E1024", "2024-03-15", "=B1*2", "5200", "125000", "0042-7781", "x"):
        assert protected not in sent
    assert table.rows[0][1] == "E1024"
    assert table.rows[1][1] == "125000"
    assert table.rows[1][2] == "0042-7781"
    assert table.rows[1][0] == "The report was written badly."
    assert table.cell_grammar_texts[1][0] == "The report was written badly."
    assert table.cell_grammar_texts[0][1] is None
    assert info["cells_sent"] == 3
    assert info["cells_preserved"] == 7


def test_grammar_correct_blocks_skips_numeric_blocks(monkeypatch, tmp_path):
    captured: list[list[str]] = []

    def fake_correct_texts(texts: list[str], *, label: str = "document") -> list[str]:
        captured.append(list(texts))
        return [text.replace("wrote", "written") for text in texts]

    monkeypatch.setattr(ocr_ops.grammar_service, "correct_texts", fake_correct_texts)
    blocks = [
        TextBlock(kind="paragraph", text="125000", y=0.0, x=0.0, height=10.0, confidence=0.97),
        TextBlock(
            kind="paragraph",
            text="The report was wrote badly.",
            y=10.0,
            x=0.0,
            height=10.0,
            confidence=0.96,
        ),
    ]
    ctx = ConversionContext(
        source_path=tmp_path / "source.png",
        src_format="png",
        dst_format="txt",
        workdir=tmp_path,
        grammar=True,
    )
    info = _correct_blocks(ctx, blocks)
    assert captured == [["The report was wrote badly."]]
    assert blocks[0].text == "125000" and blocks[0].ocr_text == "125000"
    assert blocks[1].text == "The report was written badly."
    assert blocks[1].ocr_text == "The report was wrote badly."
    assert info["blocks_sent"] == 1


# --------------------------------------------------------------------------- API review flow


def test_api_ocr_review_edits_regenerate_output_and_cleanup(client, alice, bob):
    headers = alice["headers"]
    sample_path = _sample("bordered_table")
    sample_bytes = sample_path.read_bytes()

    _, response = upload_and_convert(client, headers, sample_path, "xlsx")
    assert response.status_code == 200, response.text
    conv = response.json()
    assert conv["status"] == "completed", conv.get("error_message")
    assert conv["ocr_used"] is True
    meta = conv["ocr_metadata"]
    assert meta and meta["tables"], "xlsx OCR conversion must expose table metadata"
    assert meta["total_cells"] == 16
    assert meta["tables"][0]["rows"][2][2]["text"] == "2023-11-02"
    source_url = meta["source_image_url"]
    assert source_url == f"/api/converter/ocr-source-image/{conv['id']}"
    assert "_source_image_reference" not in meta

    # Original source image is preserved and downloadable by its owner only.
    source = client.get(source_url, headers=headers)
    assert source.status_code == 200, source.text
    assert source.headers["content-type"].startswith("image/png")
    assert source.content == sample_bytes
    assert client.get(source_url, headers=bob["headers"]).status_code == 404

    # Ownership and validation failures are rejected without touching metadata.
    edit_payload = {"edits": [{"table_index": 0, "row": 0, "column": 0, "text": "Staff Member"}]}
    assert client.patch(f"/api/converter/ocr-review/{conv['id']}", headers=bob["headers"], json=edit_payload).status_code == 404
    bad = client.patch(
        f"/api/converter/ocr-review/{conv['id']}",
        headers=headers,
        json={"edits": [{"table_index": 0, "row": 99, "column": 0, "text": "x"}]},
    )
    assert bad.status_code == 400
    assert "out of range" in bad.json()["detail"].lower()

    # Save inline edits and regenerate the real XLSX.
    original_conf = meta["tables"][0]["rows"][2][2]["confidence"]
    original_ocr = meta["tables"][0]["rows"][2][2]["ocr_text"]
    patch = client.patch(
        f"/api/converter/ocr-review/{conv['id']}",
        headers=headers,
        json={
            "edits": [
                {"table_index": 0, "row": 0, "column": 0, "text": "Staff Member"},
                {"table_index": 0, "row": 2, "column": 2, "text": "2023-11-03"},
            ]
        },
    )
    assert patch.status_code == 200, patch.text
    updated = patch.json()
    cells = updated["ocr_metadata"]["tables"][0]["rows"]
    assert cells[0][0]["text"] == "Staff Member"
    assert cells[0][0]["reviewed"] is True and cells[0][0]["edited"] is True
    assert cells[2][2]["text"] == "2023-11-03"
    assert cells[2][2]["ocr_text"] == original_ocr
    assert cells[2][2]["confidence"] == original_conf
    assert updated["ocr_metadata"]["review"]["reviewed_cells"] == 2
    assert updated["ocr_metadata"]["review"]["applied_edits"] == 2
    assert updated["ocr_metadata"]["source_image_url"] == source_url
    assert updated["output_size"] and updated["output_size"] > 0

    from openpyxl import load_workbook

    download = client.get(updated["download_url"], headers=headers)
    assert download.status_code == 200
    wb = load_workbook(io.BytesIO(download.content))
    ws = wb["Table 1"]
    assert ws["A1"].value == "Staff Member"
    assert ws["C3"].value == "2023-11-03"

    # Persisted state survives status/history reads.
    status_body = client.get(f"/api/converter/status/{conv['id']}", headers=headers).json()
    assert status_body["ocr_metadata"]["tables"][0]["rows"][0][0]["text"] == "Staff Member"
    history = client.get("/api/converter/history", headers=headers).json()
    assert history["items"][0]["ocr_metadata"]["review"]["reviewed_cells"] == 2

    # Deleting the record also removes the preserved source image asset.
    asset_dir = settings.uploads_path / "conversion_assets" / str(alice["user"]["id"])
    assert asset_dir.is_dir() and list(asset_dir.iterdir())
    deleted = client.delete(f"/api/converter/history/{conv['id']}", headers=headers)
    assert deleted.status_code == 200
    assert not list(asset_dir.iterdir()) if asset_dir.exists() else True
    assert client.get(source_url, headers=headers).status_code == 404
    assert client.patch(f"/api/converter/ocr-review/{conv['id']}", headers=headers, json=edit_payload).status_code == 404


def test_api_text_ocr_metadata_and_review_rejection(client, alice, image_text_file):
    headers = alice["headers"]
    _, response = upload_and_convert(client, headers, image_text_file, "txt")
    assert response.status_code == 200, response.text
    conv = response.json()
    assert conv["status"] == "completed", conv.get("error_message")
    meta = conv["ocr_metadata"]
    assert meta and meta["regions"]
    assert meta["total_regions"] == len(meta["regions"])
    assert 0.0 < meta["average_confidence"] <= 1.0
    assert meta["blocks"] and meta["source_image_url"]
    assert meta["tables"] == []
    for region in meta["regions"]:
        assert 0.0 <= region["confidence"] <= 1.0
        assert region["low_confidence"] is (region["confidence"] < meta["confidence_threshold"])
        assert len(region["box"]) == 4
    assert meta["preprocessing"]["strategy"]
    source = client.get(meta["source_image_url"], headers=headers)
    assert source.status_code == 200 and source.content[:8] == b"\x89PNG\r\n\x1a\n"

    # A text-only conversion has no table cells to edit.
    review = client.patch(
        f"/api/converter/ocr-review/{conv['id']}",
        headers=headers,
        json={"edits": [{"table_index": 0, "row": 0, "column": 0, "text": "x"}]},
    )
    assert review.status_code == 400
    assert "no editable" in review.json()["detail"].lower()


# --------------------------------------------------------------------------- perspective, structure, signature


def test_preprocessing_perspective_page_boundary_and_mapping():
    path = SAMPLES_DIR / "perspective_document.png"
    assert path.is_file()
    image = load_image_rgb(path)
    original_copy = image.copy()
    quad, info = _detect_page_quad(image)
    assert quad is not None and info["detected"] is True
    assert info["corner_deviation"] >= 0.008

    prepared = prepare_image_for_ocr(image)
    # Original pixels are preserved unchanged; the perspective transform is
    # projective (3x3) and maps prepared coordinates back onto the page quad.
    assert np.array_equal(prepared.original_rgb, original_copy)
    assert prepared.diagnostics["perspective_corrected"] is True
    assert prepared.forward_matrix is not None and prepared.forward_matrix.shape == (3, 3)
    assert prepared.inverse_matrix is not None and prepared.inverse_matrix.shape == (3, 3)
    mapped = prepared.map_box_to_original(
        (0.0, 0.0, float(prepared.prepared_size[0]), float(prepared.prepared_size[1]))
    )
    page_w, page_h = prepared.original_size
    assert 150.0 <= mapped[0] <= 300.0
    assert 80.0 <= mapped[1] <= 150.0
    assert page_w - 350.0 <= mapped[2] <= page_w - 150.0
    assert page_h - 200.0 <= mapped[3] <= page_h - 50.0

    raw_lines = reading_order(ocr_manager.recognize(prepared.image_rgb))
    lines = prepared.to_original_lines(raw_lines)
    text = " ".join(line.text for line in lines)
    expected = (
        "DAILY ELECTRICAL REPORT Record No. EL-2024-018 Issue Date 12/06/2024 "
        "Shift A inspected the main distribution board. The standby pump was tested "
        "and returned to service. All protective relays were checked and found normal. "
        "Supervisor approval is recorded below."
    )
    metrics = text_metrics(expected, text, raw_lines)
    assert metrics["word_accuracy_pct"] >= 88.0, (metrics, text)
    assert metrics["char_accuracy_pct"] >= 96.0, (metrics, text)
    for token in ("EL-2024-018", "12/06/2024", "distribution", "Supervisor"):
        assert token in text, (token, text)
    # Mapped line boxes stay inside the original image bounds and inside the
    # detected page region (plus a small recognition margin).
    for line in lines:
        assert 0.0 <= line.box[0] < line.box[2] <= page_w
        assert 0.0 <= line.box[1] < line.box[3] <= page_h
        assert line.box[0] >= mapped[0] - 25.0 and line.box[2] <= mapped[2] + 25.0


def test_merged_cells_empty_rows_signature_and_renderers(tmp_path):
    path = SAMPLES_DIR / "merged_signature_form.png"
    assert path.is_file()
    image = load_image_rgb(path)
    grids = detect_table_grids(image)
    assert len(grids) == 1
    table = extract_grid_table(image, grids[0])
    table.ensure_metadata()

    # Merged header (row 0, col 0 spans 2 cols), covered slot recorded as (0, 0).
    assert table.cell_spans[0][0] == (1, 2)
    assert table.cell_spans[0][1] == (0, 0)
    assert table.cell_boxes[0][0] == (100.0, 80.0, 660.0, 170.0)
    assert table.cell_boxes[0][1] is None
    assert table.rows[0][0].startswith("Maintenance")
    assert "Date" in table.rows[0][2]
    assert "2024-06-12" in table.rows[0][3]
    # All 5 rows are preserved, including the completely empty row 3.
    assert len(table.rows) == 5
    assert table.rows[3] == ["", "", "", ""]
    assert table.rows[4][0] == "1"
    assert table.cell_confidences[3] == [None, None, None, None]
    # Geometry present for every origin cell, None for covered merged slot.
    for r_idx, row in enumerate(table.cell_boxes):
        for c_idx, box in enumerate(row):
            if table.is_covered(r_idx, c_idx):
                assert box is None
            else:
                assert box is not None and len(box) == 4 and box[2] > box[0] and box[3] > box[1]
    assert all(a in ("left", "center", "right") for row in table.cell_alignments for a in row)

    # Metadata includes explicit row/column indices, coordinates and merges.
    meta = table_to_metadata(table, 0, settings.ocr_min_confidence)
    assert meta["row_count"] == 5 and meta["column_count"] == 4
    assert meta["merged_cells"] and meta["merged_cells"][0]["row_span"] == 1
    assert meta["merged_cells"][0]["col_span"] == 2
    origin = meta["rows"][0][0]
    covered = meta["rows"][0][1]
    assert origin["row_index"] == 0 and origin["column_index"] == 0
    assert origin["bbox"] == [100.0, 80.0, 660.0, 170.0]
    assert origin["row_span"] == 1 and origin["col_span"] == 2 and origin["merged"] is True
    assert covered["covered_by_merge"] is True and covered["col_span"] == 0
    assert covered["row_index"] == 0 and covered["column_index"] == 1
    assert meta["rows"][3][0]["text"] == "" and meta["rows"][3][0]["confidence"] is None

    # Round-trip and regeneration preserve merges, empty cells and geometry.
    rebuilt = metadata_to_table(meta)
    assert rebuilt.rows == table.rows
    assert rebuilt.cell_spans == table.cell_spans
    assert rebuilt.cell_boxes == table.cell_boxes
    assert rebuilt.cell_alignments == table.cell_alignments
    bundle = {"tables": [meta], "confidence_threshold": settings.ocr_min_confidence}
    with pytest.raises(ValueError, match="merged"):
        apply_cell_edits(bundle, [{"table_index": 0, "row": 0, "column": 1, "text": "x"}])
    apply_cell_edits(bundle, [{"table_index": 0, "row": 0, "column": 0, "text": "Maintenance Log Updated"}])
    rebuilt = metadata_to_table(meta)

    xlsx_path = tmp_path / "merged.xlsx"
    _write_xlsx_workbook([rebuilt], xlsx_path)
    from openpyxl import load_workbook

    wb = load_workbook(xlsx_path)
    ws = wb["Table 1"]
    # Empty row 4 and all 4 columns exist (styled cells), merge A1:B1 exists.
    assert ws.max_row == 5 and ws.max_column == 4
    assert [str(rng) for rng in ws.merged_cells.ranges] == ["A1:B1"]
    assert ws["A1"].value == "Maintenance Log Updated"
    assert ws["C1"].value == "Date"
    assert ws["D1"].value == "2024-06-12"
    assert ws["A5"].value == 1
    assert ws["A5"].data_type == "n"
    assert ws["D5"].data_type == "s"
    assert ws["A4"].value is None and ws["D4"].border.left.style == "thin"
    assert ws["A1"].border.left.style == "thin" and ws["A1"].border.right.style == "thin"
    assert ws.column_dimensions["A"].width > 8
    assert ws.row_dimensions[1].height and ws.row_dimensions[1].height > 15
    assert ws["A1"].alignment.vertical == "center"

    # Signature heuristic detects the lower-page pen strokes outside the table.
    unlabeled = detect_unlabeled_regions(image, [], [table])
    signatures = [r for r in unlabeled if r["kind"] == "signature"]
    assert signatures, unlabeled
    sx0, sy0, sx1, sy1 = signatures[0]["bbox"]
    assert 800 <= sx0 < sx1 <= 1280 and 700 <= sy0 < sy1 <= 900
    assert "not handwriting recognition" in signatures[0]["note"]

    elements = build_layout_elements([], [table], unlabeled)
    sig_idx = next(i for i, el in enumerate(elements) if el["kind"] == "signature")
    layout = _docx_layout([], [rebuilt], elements)
    assert {"kind": "signature", "index": sig_idx} in layout

    docx_path = tmp_path / "merged.docx"
    _render_docx(
        [],
        [rebuilt],
        layout,
        docx_path,
        layout_elements=elements,
        image_size=(1400, 1100),
    )
    from docx import Document

    doc = Document(docx_path)
    docx_table = doc.tables[0]
    assert len(docx_table.rows) == 5 and len(docx_table.columns) == 4
    # Merged origin and covered slot point at the same Word cell.
    assert docx_table.cell(0, 0)._tc is docx_table.cell(0, 1)._tc
    assert docx_table.cell(0, 0).text == "Maintenance Log Updated"
    assert docx_table.cell(1, 1).text == "R-2024-07"
    assert docx_table.cell(4, 0).text == "1"
    assert docx_table.cell(3, 0).text.strip() == ""
    assert docx_table.cell(0, 0)._tc.tcPr.find(
        "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}tcBorders"
    ) is not None
    paragraph_texts = [p.text for p in doc.paragraphs]
    assert any("Signature area detected" in text for text in paragraph_texts)
    # Landscape image leads to landscape page geometry.
    from docx.shared import Inches

    assert doc.sections[0].page_width > Inches(10)


def test_grammar_skips_low_confidence_and_protects_names_and_units(monkeypatch, tmp_path):
    # Protected tokens include company/proper names, acronyms and technical units.
    original = "Shree Renga Polymers installed 2 HP pump at 1500 RPM using 50 kg sealant."
    assert protected_tokens_preserved(original, original.replace("installed", "installs")) is True
    assert protected_tokens_preserved(original, original.replace("Shree", "Shri")) is False
    assert protected_tokens_preserved(original, original.replace("Renga", "Ranga")) is False
    assert protected_tokens_preserved(original, original.replace("HP", "hp")) is False
    assert protected_tokens_preserved(original, original.replace("RPM", "rpm")) is False
    assert protected_tokens_preserved(original, original.replace("kg", "kilograms")) is False
    assert protected_tokens_preserved("Use 12 V supply", "Use 12 V power") is True
    assert protected_tokens_preserved("Use 12 V supply", "Use 12 Volt supply") is False

    captured: list[list[str]] = []

    def fake_correct_texts(texts: list[str], *, label: str = "document") -> list[str]:
        captured.append(list(texts))
        return [text.replace("wrote", "written") for text in texts]

    monkeypatch.setattr(ocr_ops.grammar_service, "correct_texts", fake_correct_texts)
    ctx = ConversionContext(
        source_path=tmp_path / "source.png",
        src_format="png",
        dst_format="docx",
        workdir=tmp_path,
        grammar=True,
    )
    blocks = [
        TextBlock(kind="paragraph", text="The report was wrote today.", y=0, x=0, height=10, confidence=0.96),
        TextBlock(kind="paragraph", text="Total is unclear", y=20, x=0, height=10, confidence=0.58),
    ]
    info = _correct_blocks(ctx, blocks)
    assert captured == [["The report was wrote today."]]
    assert info["blocks_sent"] == 1
    assert info["blocks_low_confidence_skipped"] == 1
    assert blocks[0].text == "The report was written today."
    # Low-confidence block remains untouched OCR and is flagged for review.
    assert blocks[1].text == "Total is unclear" and blocks[1].ocr_text == "Total is unclear"
    assert any("low-confidence" in w.lower() for w in ctx.warnings)

    captured.clear()
    table = ExtractedTable(
        rows=[["The report was wrote badly.", "Low confidence note"], ["E1024", "5200"]],
        cell_confidences=[[0.95, 0.55], [0.99, 0.99]],
    )
    table.ensure_metadata()
    ctx2 = ConversionContext(
        source_path=tmp_path / "source.png",
        src_format="png",
        dst_format="xlsx",
        workdir=tmp_path,
        grammar=True,
    )
    tinfo = _correct_tables(ctx2, [table])
    assert captured == [["The report was wrote badly."]]
    assert tinfo["cells_sent"] == 1
    assert tinfo["cells_low_confidence_skipped"] == 1
    assert table.rows[0][0] == "The report was written badly."
    assert table.rows[0][1] == "Low confidence note"
    assert table.cell_grammar_texts[0][1] is None
    assert table.cell_grammar_texts[1][0] is None
    assert any("low-confidence" in w.lower() for w in ctx2.warnings)


def test_searchable_pdf_has_original_image_and_invisible_text(tmp_path):
    metadata = _metadata_fixture()
    source = tmp_path / "source.png"
    Image.new("RGB", (320, 120), "white").save(source)
    dest = tmp_path / "searchable.pdf"
    build_searchable_pdf(metadata, source, dest)
    assert dest.read_bytes()[:5] == b"%PDF-"
    import fitz

    with fitz.open(dest) as doc:
        assert doc.page_count == 1
        page = doc[0]
        assert len(page.get_images(full=True)) == 1
        text = page.get_text()
        assert "Widget" in text and "The invoice total is 125000." in text
        # The text layer is invisible: rendering flags are text render mode 3
        # (no visible fill/stroke) or equivalent invisible Tr in the content.
        assert "3 Tr" in page.read_contents().decode("latin-1", errors="ignore")


def test_api_merged_form_full_pipeline_review_and_searchable_pdf(client, alice):
    headers = alice["headers"]
    path = SAMPLES_DIR / "merged_signature_form.png"
    _, response = upload_and_convert(client, headers, path, "xlsx")
    assert response.status_code == 200, response.text
    conv = response.json()
    assert conv["status"] == "completed", conv.get("error_message")
    meta = conv["ocr_metadata"]
    assert meta and meta["tables"]
    table = meta["tables"][0]
    assert table["row_count"] == 5 and table["column_count"] == 4
    assert table["merged_cells"] and table["merged_cells"][0]["col_span"] == 2
    assert table["rows"][3][0]["text"] == ""
    assert table["rows"][0][0]["bbox"] and table["rows"][0][1]["covered_by_merge"] is True
    # Original image coordinate space is used for mapped table/cell boxes.
    assert table["bbox"][2] <= 1400 and table["bbox"][3] <= 1100
    kinds = [el["kind"] for el in meta["layout_elements"]]
    assert "table" in kinds and "signature" in kinds
    assert any("merged" in str(c["method"]) or "grid" in str(c["method"]) for c in [meta["layout_elements"][0]])

    # Covered merged slots cannot be edited; origin edits regenerate merged output.
    bad = client.patch(
        f"/api/converter/ocr-review/{conv['id']}",
        headers=headers,
        json={"edits": [{"table_index": 0, "row": 0, "column": 1, "text": "x"}]},
    )
    assert bad.status_code == 400 and "merged" in bad.json()["detail"].lower()
    good = client.patch(
        f"/api/converter/ocr-review/{conv['id']}",
        headers=headers,
        json={"edits": [{"table_index": 0, "row": 4, "column": 1, "text": "Seal replaced"}]},
    )
    assert good.status_code == 200, good.text
    updated = good.json()
    from openpyxl import load_workbook

    download = client.get(updated["download_url"], headers=headers)
    wb = load_workbook(io.BytesIO(download.content))
    ws = wb["Table 1"]
    assert ws["B5"].value == "Seal replaced"
    assert [str(rng) for rng in ws.merged_cells.ranges] == ["A1:B1"]
    assert ws.max_row == 5 and ws["A4"].value is None

    # Searchable PDF: distinct from original-image PDF; not editable, has text layer.
    pdf = client.get(f"/api/converter/ocr-searchable-pdf/{conv['id']}", headers=headers)
    assert pdf.status_code == 200, pdf.text
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert pdf.headers.get("x-smartreport-pdf-type") == "searchable-text-layer"
    assert pdf.headers.get("x-smartreport-editable") == "false"
    assert pdf.content[:5] == b"%PDF-"
    import fitz

    with fitz.open(stream=pdf.content, filetype="pdf") as doc:
        assert doc.page_count == 1
        assert len(doc[0].get_images(full=True)) == 1
        assert "Seal replaced" in doc[0].get_text()
    # Ownership isolation and missing metadata handling.
    bob_headers = {"Authorization": "Bearer " + client.post(
        "/api/auth/register",
        json={"full_name": "Bob Tester", "email": "bob-pdf@example.com", "password": "Passw0rd123", "confirm_password": "Passw0rd123"},
    ).json()["access_token"]}
    assert client.get(f"/api/converter/ocr-searchable-pdf/{conv['id']}", headers=bob_headers).status_code == 404
    assert client.get("/api/converter/ocr-searchable-pdf/999999", headers=headers).status_code == 404


def test_api_perspective_document_docx_pipeline_uses_original_coordinates(client, alice):
    headers = alice["headers"]
    path = SAMPLES_DIR / "perspective_document.png"
    _, response = upload_and_convert(client, headers, path, "docx")
    assert response.status_code == 200, response.text
    conv = response.json()
    assert conv["status"] == "completed", conv.get("error_message")
    meta = conv["ocr_metadata"]
    assert meta["preprocessing"]["perspective_corrected"] is True
    assert meta["image"]["original_width"] == 1600 and meta["image"]["original_height"] == 1100

    from docx import Document

    download = client.get(conv["download_url"], headers=headers)
    assert download.status_code == 200
    doc = Document(io.BytesIO(download.content))
    doc_text = "\n".join(p.text for p in doc.paragraphs)
    for token in ("DAILY ELECTRICAL REPORT", "EL-2024-018", "distribution", "Supervisor"):
        assert token in doc_text, (token, doc_text)

    # Layout metadata boxes are reported in original image coordinates and stay
    # inside the photographed page boundary (not the rectified image size).
    kinds = {el["kind"] for el in meta["layout_elements"]}
    assert "heading" in kinds and "paragraph" in kinds
    for region in meta["regions"]:
        x0, y0, x1, y1 = region["box"]
        assert 150 <= x0 < x1 <= 1450 and 80 <= y0 < y1 <= 1050, region
    for element in meta["layout_elements"]:
        x0, y0, x1, y1 = element["bbox"]
        assert 0 <= x0 <= x1 <= 1600 and 0 <= y0 <= y1 <= 1100, element


def test_large_image_preprocessing_bounds_and_real_ocr(tmp_path):
    canvas = Image.new("RGB", (3600, 2400), "white")
    draw = ImageDraw.Draw(canvas)
    draw.text((220, 320), "Large Format Inspection Report", fill="black", font=sample_font(122))
    draw.text(
        (220, 620),
        "The quarterly equipment audit completed successfully.",
        fill="black",
        font=sample_font(96),
    )
    path = tmp_path / "large_report.png"
    canvas.save(path)
    image = load_image_rgb(path)
    prepared = prepare_image_for_ocr(image)
    assert prepared.original_size == (3600, 2400)
    assert np.array_equal(prepared.original_rgb, image)
    # Large scans are bounded for preprocessing/OCR while the original is kept full size.
    assert max(prepared.prepared_size) <= 3200
    assert prepared.prepared_size[0] > 1600
    lines = reading_order(ocr_manager.recognize(prepared.image_rgb))
    text = " ".join(line.text for line in lines).lower()
    assert "large format inspection report" in text, text
    assert "quarterly equipment audit" in text, text


def test_real_handwritten_register_is_flagged_not_claimed_as_accurate():
    """The bundled printed-text OCR model cannot reliably read real handwriting.

    This characterization test runs the real RapidOCR pipeline on the real
    photographed handwritten maintenance register if it is present locally and
    asserts the output stays honestly low-confidence rather than being treated
    as a trustworthy transcription. Replace this expectation if a real offline
    handwriting model is installed later.
    """
    real_photo = (
        Path(__file__).resolve().parents[2]
        / "uploads"
        / "converter_uploads"
        / "5"
        / "9e1ba3f83ac74924aed02b50959f8630.jpeg"
    )
    if not real_photo.is_file():
        pytest.skip("real handwritten maintenance register photo is not present in this checkout")
    prepared = prepare_image_for_ocr(load_image_rgb(real_photo))
    lines = reading_order(ocr_manager.recognize(prepared.image_rgb))
    assert lines, "expected OCR engine to at least attempt regions on the handwritten photo"
    low_conf = [line for line in lines if line.confidence < settings.ocr_min_confidence]
    assert len(low_conf) >= max(1, len(lines) // 2), (
        "real handwriting unexpectedly produced mostly high-confidence text; re-evaluate this test "
        "and the documented handwriting limitation",
        [(round(line.confidence, 3), line.text) for line in lines],
    )
