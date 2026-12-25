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
from app.converters.ocr_ops import _correct_blocks, _correct_tables, _grid_only_prepared
from app.core.config import settings
from app.ocr.engine import OCRLine, ocr_manager
from app.ocr.layout import TextBlock, reading_order
from app.ocr.metadata import (
    apply_cell_edits,
    build_ocr_metadata,
    metadata_to_blocks,
    metadata_to_table,
    public_ocr_metadata,
    table_to_metadata,
)
from app.ocr.preprocess import _detect_orientation, load_image_rgb, prepare_image_for_ocr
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
from tests.ocr_samples import SAMPLES_DIR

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
        TextBlock(kind="paragraph", text="125000", y=0.0, x=0.0, height=10.0),
        TextBlock(kind="paragraph", text="The report was wrote badly.", y=10.0, x=0.0, height=10.0),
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
