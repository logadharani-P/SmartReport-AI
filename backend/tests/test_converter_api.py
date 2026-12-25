"""Converter registry, upload validation and API contract tests."""
from __future__ import annotations

from app.core.config import settings
from tests.conftest import upload_and_convert, upload_file


def test_formats_registry_contract(client):
    response = client.get("/api/converter/formats")
    assert response.status_code == 200
    data = response.json()

    input_ids = {item["id"] for item in data["inputs"]}
    output_ids = {item["id"] for item in data["outputs"]}
    assert input_ids == {
        "pdf", "doc", "docx", "txt", "rtf", "odt", "ppt", "pptx", "odp",
        "xls", "xlsx", "csv", "ods", "jpg", "png", "webp", "bmp", "tiff",
    }
    assert output_ids == {
        "pdf", "docx", "pptx", "xlsx", "csv", "txt", "rtf", "jpg", "png", "webp", "odt", "ods",
    }
    assert data["max_upload_mb"] == settings.max_upload_size_mb

    compat = data["compatibility"]
    routes = {(c["input_format"], c["output_format"]): c for c in compat}
    assert len(routes) == len(compat), "compatibility entries must be unique"
    for item in compat:
        assert set(item) >= {
            "input_format", "output_format", "output_label", "engine", "engine_available",
            "requires_ocr", "grammar_supported", "layout_reconstruction", "editable_output", "limitations",
        }
        assert item["input_format"] in input_ids and item["output_format"] in output_ids
        assert item["input_format"] != item["output_format"]
        assert isinstance(item["limitations"], list) and item["limitations"], "each route must disclose limitations"
        assert item["layout_reconstruction"] in {"preserved", "approximate", "not_applicable"}

    # Every supported input has at least one output route; every advertised output is reachable.
    for fmt in input_ids:
        assert any(c["input_format"] == fmt for c in compat), f"no routes for {fmt}"
    for fmt in output_ids:
        assert any(c["output_format"] == fmt for c in compat), f"output {fmt} unreachable"

    # OCR routes are flagged explicitly.
    for image_fmt in ("jpg", "png", "webp", "bmp", "tiff"):
        for out_fmt in ("docx", "txt", "pptx", "xlsx"):
            route = routes[(image_fmt, out_fmt)]
            assert route["requires_ocr"] is True
            assert route["engine_available"] is True
            assert route["grammar_supported"] is True
        assert routes[(image_fmt, "pdf")]["requires_ocr"] is False
        for image_out in ("jpg", "png", "webp"):
            if image_out != image_fmt:
                assert routes[(image_fmt, image_out)]["requires_ocr"] is False
        assert (image_fmt, image_fmt) not in routes

    # Grammar support is route-specific.
    assert ("docx", "docx") not in routes
    assert routes[("docx", "txt")]["grammar_supported"] is True
    assert routes[("docx", "txt")]["engine"] == "python-docx"
    assert routes[("rtf", "txt")]["engine"] == "LibreOffice + python-docx"
    assert routes[("docx", "pdf")]["grammar_supported"] is False
    assert routes[("pdf", "jpg")]["grammar_supported"] is False
    assert routes[("jpg", "png")]["grammar_supported"] is False
    assert data["engines"]["pymupdf"] is True
    assert data["ocr_available"] is True
    assert data["ocr_engine"] in {"paddle", "rapid"}


def test_compatibility_filter(client):
    all_routes = client.get("/api/converter/compatibility").json()
    assert len(all_routes) > 50
    docx_routes = client.get("/api/converter/compatibility", params={"input_format": "docx"}).json()
    assert docx_routes and all(r["input_format"] == "docx" for r in docx_routes)
    one = client.get(
        "/api/converter/compatibility", params={"input_format": "png", "output_format": "xlsx"}
    ).json()
    assert len(one) == 1 and one[0]["requires_ocr"] is True
    none = client.get(
        "/api/converter/compatibility", params={"input_format": "txt", "output_format": "xlsx"}
    ).json()
    assert none == []


def test_upload_txt_lists_only_real_routes(client, alice, txt_file):
    upload = upload_file(client, alice["headers"], txt_file)
    assert upload.status_code == 201, upload.text
    data = upload.json()
    assert data["input_format"] == "txt"
    assert data["input_label"] == "TXT"
    assert data["category"] == "document"
    assert data["file_size"] == txt_file.stat().st_size
    outputs = {route["output_format"] for route in data["compatibility"]}
    assert outputs == {"pdf", "docx", "odt", "rtf"}
    assert "xlsx" not in outputs and "jpg" not in outputs
    for route in data["compatibility"]:
        assert route["input_format"] == "txt"


def test_upload_rejects_unsupported_type(client, alice, unsupported_file):
    response = upload_file(client, alice["headers"], unsupported_file, mime="application/octet-stream")
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "not supported" in detail.lower() or "supported" in detail.lower()
    # No server internals leaked.
    assert "backend" not in detail.lower() and "traceback" not in detail.lower()


def test_upload_rejects_spoofed_extension(client, alice, docx_bytes):
    response = client.post(
        "/api/converter/upload",
        headers=alice["headers"],
        files={"file": ("fake.pdf", docx_bytes, "application/pdf")},
    )
    assert response.status_code == 400
    assert "does not match" in response.json()["detail"].lower() or "signature" in response.json()["detail"].lower()


def test_upload_rejects_corrupt_pdf(client, alice, corrupt_pdf_file):
    response = upload_file(client, alice["headers"], corrupt_pdf_file, mime="application/pdf")
    assert response.status_code == 400
    assert "detail" in response.json()


def test_upload_rejects_empty_file(client, alice):
    response = client.post(
        "/api/converter/upload",
        headers=alice["headers"],
        files={"file": ("empty.txt", b"", "text/plain")},
    )
    assert response.status_code == 400
    assert "empty" in response.json()["detail"].lower()


def test_upload_rejects_too_large_file(client, alice, monkeypatch, txt_file):
    monkeypatch.setattr(settings, "max_upload_size_mb", 1)
    big = txt_file.read_bytes() + b"A" * (1024 * 1024 + 10)
    response = client.post(
        "/api/converter/upload",
        headers=alice["headers"],
        files={"file": ("big.txt", big, "text/plain")},
    )
    assert response.status_code == 400
    assert "too large" in response.json()["detail"].lower()


def test_convert_validation_errors(client, alice, txt_file, docx_file):
    headers = alice["headers"]
    # Unknown upload id.
    missing = client.post(
        "/api/converter/convert", headers=headers, json={"upload_id": "0" * 32, "output_format": "pdf"}
    )
    assert missing.status_code == 404

    # Unsupported output for a valid upload.
    upload = upload_file(client, headers, txt_file)
    upload_id = upload.json()["upload_id"]
    unsupported = client.post(
        "/api/converter/convert", headers=headers, json={"upload_id": upload_id, "output_format": "xlsx"}
    )
    assert unsupported.status_code == 400
    assert "not supported" in unsupported.json()["detail"].lower()

    bogus = client.post(
        "/api/converter/convert", headers=headers, json={"upload_id": upload_id, "output_format": "exe"}
    )
    assert bogus.status_code == 400

    # AI grammar correction is refused for routes that do not support it.
    docx_upload = upload_file(client, headers, docx_file)
    grammar_pdf = client.post(
        "/api/converter/convert",
        headers=headers,
        json={"upload_id": docx_upload.json()["upload_id"], "output_format": "pdf", "grammar_correction": True},
    )
    assert grammar_pdf.status_code == 400
    assert "grammar" in grammar_pdf.json()["detail"].lower()


def test_uploaded_file_cannot_be_used_by_another_user(client, alice, bob, txt_file):
    upload = upload_file(client, alice["headers"], txt_file)
    upload_id = upload.json()["upload_id"]
    stolen = client.post(
        "/api/converter/convert", headers=bob["headers"], json={"upload_id": upload_id, "output_format": "pdf"}
    )
    assert stolen.status_code == 404


def test_download_requires_ownership_and_completion(client, alice, bob, txt_file):
    _, convert = upload_and_convert(client, alice["headers"], txt_file, "docx")
    assert convert.status_code == 200, convert.text
    conv_id = convert.json()["id"]
    assert convert.json()["status"] == "completed"

    assert client.get(f"/api/converter/download/{conv_id}", headers=bob["headers"]).status_code == 404
    assert client.get(f"/api/converter/status/{conv_id}", headers=bob["headers"]).status_code == 404
    assert client.delete(f"/api/converter/history/{conv_id}", headers=bob["headers"]).status_code == 404
    assert client.get(f"/api/converter/download/{conv_id}", headers=alice["headers"]).status_code == 200
