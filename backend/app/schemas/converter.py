from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class FormatOut(BaseModel):
    id: str
    label: str
    category: Literal["document", "presentation", "spreadsheet", "image"]
    extensions: list[str]


class CompatibilityOut(BaseModel):
    input_format: str
    output_format: str
    output_label: str
    engine: str
    engine_available: bool
    requires_ocr: bool
    grammar_supported: bool
    layout_reconstruction: Literal["preserved", "approximate", "not_applicable"]
    editable_output: bool
    limitations: list[str]


class FormatsResponse(BaseModel):
    inputs: list[FormatOut]
    outputs: list[FormatOut]
    compatibility: list[CompatibilityOut]
    max_upload_mb: int
    grammar_available: bool
    grammar_unavailable_reason: str | None
    grammar_model: str | None
    ocr_engine: str
    ocr_available: bool
    libreoffice_available: bool
    engines: dict[str, bool]


class UploadOut(BaseModel):
    upload_id: str
    original_filename: str
    input_format: str
    input_label: str
    category: str
    file_size: int
    mime_type: str | None
    compatibility: list[CompatibilityOut]
    grammar_available: bool
    grammar_unavailable_reason: str | None


class ConvertRequest(BaseModel):
    upload_id: str = Field(min_length=8, max_length=64)
    output_format: str = Field(min_length=2, max_length=16)
    grammar_correction: bool = False


class ConversionOut(BaseModel):
    id: int
    original_filename: str
    input_format: str
    output_format: str
    output_filename: str | None
    output_size: int | None
    grammar_correction_enabled: bool
    status: Literal["uploaded", "processing", "completed", "failed"]
    progress: int
    stage: str | None
    engine: str | None
    ocr_used: bool
    error_message: str | None
    warning_message: str | None
    ocr_metadata: dict | None = None
    created_at: datetime
    completed_at: datetime | None
    download_url: str | None = None


class ConversionListOut(BaseModel):
    items: list[ConversionOut]
    total: int


class OCRCellEdit(BaseModel):
    table_index: int = Field(ge=0, le=99)
    row: int = Field(ge=0, le=1000)
    column: int = Field(ge=0, le=200)
    text: str = Field(max_length=2000)


class OCRReviewRequest(BaseModel):
    edits: list[OCRCellEdit] = Field(min_length=1, max_length=200)
