import { useEffect, useMemo, useState } from "react";
import {
  CheckCircle2,
  Eye,
  Info,
  Pencil,
  Save,
  TriangleAlert,
  Wand2,
} from "lucide-react";
import { Alert, Spinner } from "./ui";
import { useToast } from "../context/ToastContext";
import { api, errorMessage } from "../lib/api";
import { formatEngineName } from "../lib/format";
import type { Conversion, OCRCellEditPayload, OCRMetadata, OCRTableCell } from "../lib/types";

type CellKey = string;

function cellKey(tableIndex: number, row: number, column: number): CellKey {
  return `${tableIndex}:${row}:${column}`;
}

function percent(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return `${(value * 100).toFixed(1)}%`;
}

function confidenceTone(confidence: number | null, low: boolean): string {
  if (confidence === null) return "badge-slate";
  if (low) return "badge-red";
  if (confidence >= 0.9) return "badge-green";
  return "badge-orange";
}

function hasMetadata(conversion: Conversion | null | undefined): conversion is Conversion & { ocr_metadata: OCRMetadata } {
  return Boolean(conversion?.ocr_metadata);
}

function cellOriginal(cell: OCRTableCell): string {
  return cell.ocr_text || "(empty cell)";
}

export function canReviewOcr(conv: Conversion | null | undefined): boolean {
  if (!conv || conv.status !== "completed" || !conv.ocr_metadata) return false;
  const meta = conv.ocr_metadata;
  return (meta.tables?.length ?? 0) > 0 || (meta.regions?.length ?? 0) > 0 || (meta.blocks?.length ?? 0) > 0;
}

export function OCRReviewPanel({
  conversion,
  onClose,
  onSaved,
}: {
  conversion: Conversion | null;
  onClose: () => void;
  onSaved: (updated: Conversion) => void;
}) {
  const toast = useToast();
  const [drafts, setDrafts] = useState<Record<CellKey, string>>({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showAllRegions, setShowAllRegions] = useState(false);

  const metadata = hasMetadata(conversion) ? conversion.ocr_metadata : null;
  const metaKey = metadata
    ? `${conversion?.id}:${metadata.review?.updated_at ?? ""}:${metadata.low_confidence_cells}`
    : "";

  useEffect(() => {
    setDrafts({});
    setError(null);
    setSaving(false);
  }, [metaKey]);

  const edits = useMemo<OCRCellEditPayload[]>(() => {
    if (!metadata) return [];
    const payload: OCRCellEditPayload[] = [];
    metadata.tables.forEach((table) => {
      table.rows.forEach((row, rIdx) => {
        row.forEach((cell, cIdx) => {
          const key = cellKey(table.index, rIdx, cIdx);
          if (!(key in drafts)) return;
          if (drafts[key] === cell.text) return;
          payload.push({
            table_index: table.index,
            row: rIdx,
            column: cIdx,
            text: drafts[key],
          });
        });
      });
    });
    return payload;
  }, [drafts, metadata]);

  if (!conversion || !metadata) return null;

  const changedKeys = new Set(edits.map((e) => cellKey(e.table_index, e.row, e.column)));
  const regions = metadata.regions ?? [];
  const lowRegions = regions.filter((region) => region.low_confidence);
  const visibleRegions = showAllRegions || lowRegions.length === 0 ? regions : lowRegions;
  const correctedBlocks = (metadata.blocks ?? []).filter((block) => block.corrected || (block.ocr_text && block.ocr_text !== block.text));
  const pre = metadata.preprocessing ?? {};
  const review = metadata.review ?? {};
  const layoutElements = metadata.layout_elements ?? [];
  const detectedSpecial = layoutElements.filter((el) => ["signature", "handwriting_region", "non_text"].includes(el.kind));
  const searchablePdfUrl = `/api/converter/ocr-searchable-pdf/${conversion.id}`;

  async function handleSave() {
    if (!conversion || edits.length === 0 || saving) return;
    setSaving(true);
    setError(null);
    try {
      const updated = await api.patch<Conversion>(`/api/converter/ocr-review/${conversion.id}`, {
        edits,
      });
      toast.success(
        `Saved ${edits.length} cell ${edits.length === 1 ? "edit" : "edits"}. The output file was regenerated.`,
      );
      onSaved(updated);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="card mt-5 p-5 sm:p-6" aria-label="OCR confidence review">
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-2.5">
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-brand-50 text-brand-600">
            <Eye className="h-4 w-4" />
          </span>
          <div>
            <h2 className="text-base font-bold text-ink">OCR confidence review</h2>
            <p className="mt-0.5 text-xs leading-relaxed text-slate-500">
              {conversion.original_filename} → {conversion.output_format.toUpperCase()}
              {conversion.engine ? ` · ${formatEngineName(conversion.engine)}` : ""}
            </p>
          </div>
        </div>
        <button type="button" className="btn btn-secondary btn-sm" onClick={onClose}>
          Close review
        </button>
      </div>

      <div className="mb-4 flex flex-wrap gap-2 text-xs">
        <span className={`badge ${confidenceTone(metadata.average_confidence, metadata.average_confidence < metadata.confidence_threshold)}`}>
          Avg OCR confidence {percent(metadata.average_confidence)}
        </span>
        <span className="badge badge-slate">Review threshold {percent(metadata.confidence_threshold)}</span>
        <span className={`badge ${metadata.low_confidence_cells > 0 ? "badge-red" : "badge-green"}`}>
          {metadata.low_confidence_cells} low-confidence {metadata.low_confidence_cells === 1 ? "cell" : "cells"}
        </span>
        <span className={`badge ${metadata.low_confidence_regions > 0 ? "badge-orange" : "badge-green"}`}>
          {metadata.low_confidence_regions} low-confidence {metadata.low_confidence_regions === 1 ? "region" : "regions"}
        </span>
        <span className="badge badge-slate">Total cells {metadata.total_cells}</span>
        {pre.strategy && <span className="badge badge-blue">Preprocess: {String(pre.strategy)}</span>}
        {typeof pre.orientation_angle === "number" && pre.orientation_angle !== 0 && (
          <span className="badge badge-slate">Orientation {pre.orientation_angle}°</span>
        )}
        {typeof pre.skew_angle === "number" && Math.abs(pre.skew_angle) >= 0.01 && (
          <span className="badge badge-slate">Deskew {pre.skew_angle}°</span>
        )}
        {Boolean(pre.perspective_corrected) && (
          <span className="badge badge-blue">Perspective corrected</span>
        )}
        {Boolean(pre.perspective && (pre.perspective as { detected?: boolean }).detected) && (
          <span className="badge badge-slate">Page boundary detected</span>
        )}
      </div>

      <p className="mb-4 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] leading-relaxed text-slate-600">
        <span className="font-semibold text-slate-700">About confidence:</span>{" "}
        {metadata.confidence_note ??
          "Scores are self-reported by the OCR engine per region/cell; they are not measured recognition accuracy and are never increased by manual edits."}
      </p>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,0.85fr)]">
        <div className="overflow-hidden rounded-2xl border border-slate-200 bg-slate-50/60">
          <div className="flex items-center justify-between border-b border-slate-200 bg-white px-3.5 py-2.5">
            <p className="text-xs font-bold text-slate-700">Original image (preserved unchanged)</p>
            {metadata.source_image_url && (
              <a
                href={metadata.source_image_url}
                target="_blank"
                rel="noreferrer"
                className="text-[11px] font-semibold text-brand-700 underline"
              >
                Open full size
              </a>
            )}
          </div>
          <div className="flex max-h-72 min-h-40 items-center justify-center overflow-auto p-2">
            {metadata.source_image_url ? (
              <img
                src={`${metadata.source_image_url}?v=${encodeURIComponent(review.updated_at ?? String(conversion.id))}`}
                alt={`Original source image for ${conversion.original_filename}`}
                className="max-h-64 w-auto max-w-full rounded-lg border border-slate-200 bg-white object-contain shadow-sm"
              />
            ) : (
              <p className="px-4 py-8 text-center text-xs text-slate-500">
                The preserved source image is not available for this conversion.
              </p>
            )}
          </div>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-slate-50/60 p-3.5 text-xs leading-relaxed text-slate-600">
          <p className="mb-1.5 flex items-center gap-1.5 font-bold text-slate-800">
            <Info className="h-3.5 w-3.5 text-slate-400" />
            How to review
          </p>
          <p>
            Cells below {percent(metadata.confidence_threshold)} confidence are highlighted in red. Edit any cell text directly,
            then save to regenerate the downloadable output. The original OCR text is kept separately and confidence scores
            are never increased by edits.
          </p>
          <p className="mt-2">
            Automatic grammar correction skips low-confidence cells/blocks and protected numeric, date, identifier, unit and
            proper-noun tokens. Review flagged cells against the preserved original image before relying on the output.
          </p>
          <a
            href={searchablePdfUrl}
            className="mt-3 inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-[11px] font-semibold text-brand-700 shadow-sm hover:border-brand-300"
            title="Original image with an invisible OCR text layer. Searchable/selectable, but NOT an editable document."
          >
            Download searchable PDF (text layer only, not editable)
          </a>
          <dl className="mt-2.5 grid grid-cols-2 gap-x-3 gap-y-1.5">
            <div>
              <dt className="text-[11px] text-slate-400">Original size</dt>
              <dd className="font-semibold text-slate-700">
                {metadata.image.original_width} × {metadata.image.original_height}px
              </dd>
            </div>
            <div>
              <dt className="text-[11px] text-slate-400">Prepared size</dt>
              <dd className="font-semibold text-slate-700">
                {metadata.image.prepared_width} × {metadata.image.prepared_height}px
              </dd>
            </div>
            <div>
              <dt className="text-[11px] text-slate-400">Output format</dt>
              <dd className="font-semibold text-slate-700">{metadata.output_format.toUpperCase()}</dd>
            </div>
            <div>
              <dt className="text-[11px] text-slate-400">Reviewed cells</dt>
              <dd className="font-semibold text-slate-700">
                {review.reviewed_cells ?? 0}
                {review.updated_at ? ` · ${new Date(review.updated_at).toLocaleString()}` : ""}
              </dd>
            </div>
          </dl>
          {metadata.output_format !== "xlsx" && metadata.output_format !== "docx" && (
            <p className="mt-2.5 text-[11px] text-slate-500">
              Region confidences are shown below. Cell editing is available for table-based outputs; text outputs keep
              original OCR text and corrections in the metadata.
            </p>
          )}
        </div>
      </div>

      {(metadata.tables?.length ?? 0) > 0 && (
        <div className="mt-5 space-y-4">
          {metadata.tables.map((table) => (
            <div key={`${table.index}-${table.id ?? "table"}`} className="overflow-hidden rounded-2xl border border-slate-200">
              <div className="flex flex-wrap items-center gap-2 border-b border-slate-200 bg-slate-50/70 px-3.5 py-3">
                <p className="text-sm font-bold text-ink">{table.sheet_name ?? `Table ${table.index + 1}`}</p>
                <span className={`badge ${table.source === "grid" ? "badge-blue" : "badge-orange"}`}>
                  {table.source === "grid" ? "Grid lines detected" : "Alignment inferred"}
                </span>
                {table.low_confidence_cells > 0 ? (
                  <span className="badge badge-red">
                    <TriangleAlert className="h-3 w-3" />
                    {table.low_confidence_cells} to review
                  </span>
                ) : (
                  <span className="badge badge-green">
                    <CheckCircle2 className="h-3 w-3" />
                    No cells below threshold
                  </span>
                )}
                <span className="ml-auto text-[11px] text-slate-500">
                  {table.rows.length} rows × {Math.max(0, ...table.rows.map((row) => row.length))} cols
                </span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left align-top text-xs">
                  <tbody>
                    {table.rows.map((row, rIdx) => (
                      <tr key={rIdx}>
                        {row.map((cell, cIdx) => {
                          if (cell.covered_by_merge) return null;
                          const key = cellKey(table.index, rIdx, cIdx);
                          const value = drafts[key] ?? cell.text;
                          const dirty = changedKeys.has(key);
                          const displayConf = cell.confidence;
                          const rowSpan = cell.row_span && cell.row_span > 1 ? cell.row_span : undefined;
                          const colSpan = cell.col_span && cell.col_span > 1 ? cell.col_span : undefined;
                          return (
                            <td
                              key={cIdx}
                              rowSpan={rowSpan}
                              colSpan={colSpan}
                              className={`min-w-[170px] border border-slate-200 p-2 align-top ${
                                cell.low_confidence ? "bg-rose-50/70" : "bg-white"
                              }`}
                              title={
                                cell.bbox
                                  ? `Cell row ${(cell.row_index ?? rIdx) + 1}, column ${(cell.column_index ?? cIdx) + 1}` +
                                    `${cell.alignment ? ` · ${cell.alignment} aligned` : ""}` +
                                    `${cell.merged ? ` · merged ${cell.row_span ?? 1}×${cell.col_span ?? 1}` : ""}` +
                                    ` · box [${cell.bbox.map((n) => Math.round(n)).join(", ")}]`
                                  : undefined
                              }
                            >
                              <div className="mb-1 flex flex-wrap items-center gap-1">
                                <span className={`badge ${confidenceTone(displayConf, cell.low_confidence)}`}>
                                  {cell.low_confidence && <TriangleAlert className="h-3 w-3" />}
                                  {confidenceTone(displayConf, false) === "badge-slate" ? "Empty" : percent(displayConf)}
                                  {cell.low_confidence ? " · review" : ""}
                                </span>
                                {(cell.merged || rowSpan || colSpan) && (
                                  <span className="badge badge-slate">
                                    Merged {cell.row_span ?? 1}×{cell.col_span ?? 1}
                                  </span>
                                )}
                                {cell.alignment && cell.alignment !== "left" && (
                                  <span className="badge badge-slate">{cell.alignment}</span>
                                )}
                                {cell.grammar_text && cell.grammar_text !== cell.ocr_text && (
                                  <span className="badge badge-purple">
                                    <Wand2 className="h-3 w-3" />
                                    Grammar
                                  </span>
                                )}
                                {dirty ? (
                                  <span className="badge badge-orange">
                                    <Pencil className="h-3 w-3" />
                                    Unsaved
                                  </span>
                                ) : cell.edited ? (
                                  <span className="badge badge-orange">Edited</span>
                                ) : cell.reviewed ? (
                                  <span className="badge badge-green">Reviewed</span>
                                ) : null}
                              </div>
                              <textarea
                                value={value}
                                rows={Math.min(4, Math.max(1, Math.ceil((value.length || 1) / 22)))}
                                onChange={(event) => {
                                  const next = event.target.value;
                                  setDrafts((current) => ({ ...current, [key]: next }));
                                }}
                                aria-label={`Table ${table.index + 1}, row ${rIdx + 1}, column ${cIdx + 1}`}
                                spellCheck={false}
                                className={`w-full resize-y rounded-lg border px-2 py-1.5 font-medium text-slate-800 outline-none transition focus:border-brand-400 focus:ring-2 focus:ring-brand-100 ${
                                  cell.low_confidence ? "border-rose-300 bg-white" : "border-slate-200 bg-white"
                                }`}
                              />
                              {cell.grammar_text && cell.grammar_text !== cell.ocr_text && cell.grammar_text === cell.text && (
                                <p className="mt-1 rounded-md bg-purple-50 px-1.5 py-1 text-[10px] leading-snug text-purple-700">
                                  AI grammar suggestion applied; original OCR below.
                                </p>
                              )}
                              {value !== cell.ocr_text && (
                                <p className="mt-1 rounded-md bg-slate-100 px-1.5 py-1 text-[11px] leading-snug text-slate-600">
                                  <span className="font-semibold text-slate-500">Original OCR:</span> {cellOriginal(cell)}
                                </p>
                              )}
                              {cell.engine_raw_text && cell.engine_raw_text !== cell.ocr_text && (
                                <p className="mt-0.5 text-[10px] leading-snug text-slate-400">
                                  Engine text: {cell.engine_raw_text}
                                </p>
                              )}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
        </div>
      )}

      {detectedSpecial.length > 0 && (
        <div className="mt-5 rounded-2xl border border-slate-200">
          <div className="border-b border-slate-200 bg-slate-50/70 px-3.5 py-3">
            <p className="text-sm font-bold text-ink">Detected signature / handwriting / non-text areas</p>
            <p className="text-[11px] text-slate-500">
              Detected by conservative image-region heuristics for layout preservation. This is not handwriting recognition:
              text in these areas should be checked against the original image.
            </p>
          </div>
          <div className="divide-y divide-slate-100">
            {detectedSpecial.map((el) => (
              <div key={el.id ?? `${el.kind}-${el.bbox.join("-")}`} className="flex flex-wrap items-center gap-2 px-3.5 py-2.5 text-xs">
                <span
                  className={`badge ${
                    el.kind === "signature"
                      ? "badge-purple"
                      : el.kind === "handwriting_region"
                        ? "badge-orange"
                        : "badge-slate"
                  }`}
                >
                  {el.kind === "signature"
                    ? "Signature area"
                    : el.kind === "handwriting_region"
                      ? "Unlabelled / handwriting-like area"
                      : "Non-text region"}
                </span>
                <span className="text-[11px] text-slate-500">
                  box [{el.bbox.map((n) => Math.round(n)).join(", ")}]
                  {el.method ? ` · ${el.method.replaceAll("_", " ")}` : ""}
                </span>
                {el.note && <span className="text-[11px] text-slate-400">{el.note}</span>}
              </div>
            ))}
          </div>
        </div>
      )}

      {(regions.length > 0 || correctedBlocks.length > 0) && (
        <div className="mt-5 rounded-2xl border border-slate-200">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-slate-50/70 px-3.5 py-3">
            <div>
              <p className="text-sm font-bold text-ink">Text regions &amp; original OCR comparison</p>
              <p className="text-[11px] text-slate-500">
                Confidence is calculated by the OCR engine for each region. Numbers, dates and identifiers are never sent to
                AI grammar correction.
              </p>
            </div>
            {lowRegions.length > 0 && regions.length > lowRegions.length && (
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setShowAllRegions((current) => !current)}
              >
                {showAllRegions ? `Show only flagged (${lowRegions.length})` : `Show all regions (${regions.length})`}
              </button>
            )}
          </div>
          <div className="max-h-80 divide-y divide-slate-100 overflow-y-auto">
            {visibleRegions.map((region) => (
              <div key={region.index} className="flex items-start gap-3 px-3.5 py-2.5 text-xs">
                <span className={`badge shrink-0 ${confidenceTone(region.confidence, region.low_confidence)}`}>
                  {region.low_confidence && <TriangleAlert className="h-3 w-3" />}
                  {percent(region.confidence)}
                </span>
                <div className="min-w-0 flex-1">
                  <p className="break-words font-medium text-slate-800">{region.text || "(no text)"}</p>
                  {region.raw_text && region.raw_text !== region.text && (
                    <p className="mt-0.5 text-[11px] text-slate-500">
                      Engine text before spacing restoration: {region.raw_text}
                    </p>
                  )}
                </div>
                {region.low_confidence && <span className="badge badge-red shrink-0">Review</span>}
              </div>
            ))}
            {correctedBlocks.map((block) => (
              <div key={`block-${block.index}`} className="flex items-start gap-3 px-3.5 py-2.5 text-xs">
                <span className={`badge shrink-0 ${confidenceTone(block.confidence, block.low_confidence)}`}>
                  {percent(block.confidence)}
                </span>
                <div className="min-w-0 flex-1">
                  <p className="break-words font-medium text-slate-800">{block.text}</p>
                  {block.ocr_text && block.ocr_text !== block.text && (
                    <p className="mt-0.5 text-[11px] text-slate-500">
                      Original OCR before AI grammar correction: {block.ocr_text}
                    </p>
                  )}
                </div>
                <span className="badge badge-purple shrink-0">
                  <Wand2 className="h-3 w-3" />
                  AI corrected
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {error && (
        <div className="mt-4">
          <Alert kind="error">{error}</Alert>
        </div>
      )}

      <div className="mt-5 flex flex-col gap-3 border-t border-slate-100 pt-4 sm:flex-row sm:items-center sm:justify-between">
        <p className="text-xs text-slate-500">
          {edits.length > 0
            ? `${edits.length} unsaved cell ${edits.length === 1 ? "change" : "changes"} · saving regenerates the ${metadata.output_format.toUpperCase()} file.`
            : "Edit any highlighted cell above, then save to regenerate the output file."}
        </p>
        <div className="flex items-center gap-2">
          <button type="button" className="btn btn-secondary btn-sm" onClick={onClose} disabled={saving}>
            Close
          </button>
          <button
            type="button"
            className="btn btn-primary btn-sm min-w-40"
            disabled={edits.length === 0 || saving}
            onClick={() => void handleSave()}
          >
            {saving ? <Spinner className="h-3.5 w-3.5" /> : <Save className="h-3.5 w-3.5" />}
            {saving ? "Saving & regenerating…" : `Save edits (${edits.length})`}
          </button>
        </div>
      </div>
    </section>
  );
}
