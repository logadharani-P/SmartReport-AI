import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from "react";
import {
  ArrowLeftRight,
  CheckCircle2,
  CircleAlert,
  Clock3,
  Download,
  Eye,
  FileUp,
  History,
  Info,
  LoaderCircle,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Trash2,
  TriangleAlert,
  UploadCloud,
  Wand2,
  X,
} from "lucide-react";
import { FormatIcon } from "../components/FormatIcon";
import { OCRReviewPanel, canReviewOcr } from "../components/OCRReviewPanel";
import {
  Alert,
  ConfirmDialog,
  ConvertedBadges,
  EmptyState,
  PageHeader,
  ProgressBar,
  Spinner,
  StatusBadge,
} from "../components/ui";
import { useToast } from "../context/ToastContext";
import { api, errorMessage } from "../lib/api";
import { formatBytes, formatDate, formatEngineName, pluralize } from "../lib/format";
import type {
  Compatibility,
  Conversion,
  ConversionList,
  FormatsResponse,
  UploadResponse,
} from "../lib/types";

const FILTERS = [
  { id: "all", label: "All" },
  { id: "completed", label: "Completed" },
  { id: "failed", label: "Failed" },
] as const;

type FilterId = (typeof FILTERS)[number]["id"];

const CATEGORY_LABEL: Record<string, string> = {
  document: "Document",
  presentation: "Presentation",
  spreadsheet: "Spreadsheet",
  image: "Image",
};

function LayoutBadge({ value }: { value: Compatibility["layout_reconstruction"] }) {
  if (value === "preserved") return <span className="badge badge-green">Layout preserved</span>;
  if (value === "approximate") return <span className="badge badge-orange">Layout approximate</span>;
  return <span className="badge badge-slate">Layout N/A</span>;
}

export function ConverterPage() {
  const toast = useToast();
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [formats, setFormats] = useState<FormatsResponse | null>(null);
  const [formatsError, setFormatsError] = useState<string | null>(null);

  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [upload, setUpload] = useState<UploadResponse | null>(null);
  const [selectedOutput, setSelectedOutput] = useState<string | null>(null);
  const [grammar, setGrammar] = useState(false);

  const [starting, setStarting] = useState(false);
  const [active, setActive] = useState<Conversion | null>(null);
  const [convertError, setConvertError] = useState<string | null>(null);
  const [downloadingId, setDownloadingId] = useState<number | null>(null);

  const [history, setHistory] = useState<ConversionList | null>(null);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [filter, setFilter] = useState<FilterId>("all");
  const [deleting, setDeleting] = useState<Conversion | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [reviewing, setReviewing] = useState<Conversion | null>(null);

  const pollRef = useRef<number | null>(null);
  const activeIdRef = useRef<number | null>(null);

  const stopPolling = useCallback(() => {
    if (pollRef.current !== null) {
      window.clearInterval(pollRef.current);
      pollRef.current = null;
    }
  }, []);

  const loadFormats = useCallback(async () => {
    setFormatsError(null);
    try {
      const data = await api.get<FormatsResponse>("/api/converter/formats");
      setFormats(data);
    } catch (err) {
      setFormatsError(errorMessage(err));
    }
  }, []);

  const loadHistory = useCallback(async (nextFilter: FilterId) => {
    setHistoryError(null);
    setHistoryLoading(true);
    try {
      const params = new URLSearchParams({ limit: "12", offset: "0" });
      if (nextFilter !== "all") params.set("status", nextFilter);
      const data = await api.get<ConversionList>(`/api/converter/history?${params.toString()}`);
      setHistory(data);
    } catch (err) {
      setHistoryError(errorMessage(err));
    } finally {
      setHistoryLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadFormats();
  }, [loadFormats]);

  useEffect(() => {
    void loadHistory(filter);
  }, [filter, loadHistory]);

  useEffect(() => {
    if (!reviewing) return;
    document.getElementById("ocr-review-panel")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [reviewing?.id]);

  const applyStatus = useCallback(
    (conv: Conversion) => {
      setActive((current) => (current && current.id === conv.id ? conv : current));
      setReviewing((current) => (current && current.id === conv.id ? conv : current));
      setHistory((current) => {
        if (!current) return current;
        const exists = current.items.some((item) => item.id === conv.id);
        if (!exists) return current;
        return {
          ...current,
          items: current.items.map((item) => (item.id === conv.id ? conv : item)),
        };
      });
    },
    [],
  );

  const startPolling = useCallback(
    (conversionId: number) => {
      stopPolling();
      activeIdRef.current = conversionId;
      const tick = async () => {
        if (activeIdRef.current !== conversionId) return;
        try {
          const status = await api.get<Conversion>(`/api/converter/status/${conversionId}`);
          if (activeIdRef.current !== conversionId) return;
          applyStatus(status);
          if (status.status === "completed") {
            stopPolling();
            setHistoryLoading(true);
            void loadHistory(filter).finally(() => setHistoryLoading(false));
            toast.success(`${status.output_filename ?? "Your file"} is ready to download.`);
          } else if (status.status === "failed") {
            stopPolling();
            void loadHistory(filter);
          }
        } catch (err) {
          stopPolling();
          setConvertError(errorMessage(err));
        }
      };
      void tick();
      pollRef.current = window.setInterval(() => void tick(), 1300);
    },
    [applyStatus, filter, loadHistory, stopPolling, toast],
  );

  useEffect(() => {
    return () => {
      stopPolling();
      activeIdRef.current = null;
    };
  }, [stopPolling]);

  const routes = upload?.compatibility ?? [];
  const route = useMemo(
    () => routes.find((item) => item.output_format === selectedOutput) ?? null,
    [routes, selectedOutput],
  );

  async function handleFile(file: File | null | undefined) {
    if (!file || uploading) return;
    setUploadError(null);
    setConvertError(null);
    setUploading(true);
    stopPolling();
    activeIdRef.current = null;
    try {
      const formData = new FormData();
      formData.append("file", file, file.name);
      const result = await api.upload<UploadResponse>("/api/converter/upload", formData);
      setUpload(result);
      setSelectedOutput(null);
      setGrammar(false);
      setActive(null);
      setReviewing(null);
    } catch (err) {
      setUpload(null);
      setUploadError(errorMessage(err));
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  async function handleConvert() {
    if (!upload || !route || starting) return;
    setConvertError(null);
    setStarting(true);
    stopPolling();
    try {
      const created = await api.post<Conversion>("/api/converter/convert", {
        upload_id: upload.upload_id,
        output_format: route.output_format,
        grammar_correction: grammar && route.grammar_supported,
      });
      // The queued response carries the record id; the job runs right away on the server.
      const queued: Conversion = { ...created, progress: created.progress || 0 };
      setActive(queued);
      activeIdRef.current = queued.id;
      void loadHistory(filter);
      startPolling(queued.id);
    } catch (err) {
      setConvertError(errorMessage(err));
    } finally {
      setStarting(false);
    }
  }

  async function handleDownload(conv: Conversion) {
    if (!conv.download_url) return;
    setDownloadingId(conv.id);
    try {
      await api.download(conv.download_url, conv.output_filename ?? "converted-file");
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setDownloadingId(null);
    }
  }

  async function handleDelete() {
    if (!deleting) return;
    setDeleteBusy(true);
    try {
      await api.delete(`/api/converter/history/${deleting.id}`);
      toast.success("Conversion record removed.");
      if (active?.id === deleting.id) {
        stopPolling();
        activeIdRef.current = null;
        setActive(null);
      }
      if (reviewing?.id === deleting.id) setReviewing(null);
      setDeleting(null);
      await loadHistory(filter);
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setDeleteBusy(false);
    }
  }

  function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    const file = event.dataTransfer.files?.[0];
    if (file) void handleFile(file);
  }

  function pickOutput(outputFormat: string) {
    setSelectedOutput((current) => (current === outputFormat ? null : outputFormat));
    setGrammar(false);
    setConvertError(null);
  }

  const uploadingLabel = uploading ? "Inspecting and validating your file…" : "";
  const grammarAvailable = upload?.grammar_available ?? formats?.grammar_available ?? false;
  const grammarReason = upload?.grammar_unavailable_reason ?? formats?.grammar_unavailable_reason ?? null;
  const grammarModel = formats?.grammar_model ?? null;
  const maxMb = formats?.max_upload_mb ?? 25;

  return (
    <div className="animate-fade-up">
      <PageHeader
        eyebrow="Universal Document Converter"
        title="Convert files — for real"
        description="Upload a document, presentation, spreadsheet or image. We verify the actual file, offer only compatible outputs, and tell you honestly when something cannot be done."
      />

      {formatsError && (
        <div className="mb-5">
          <Alert kind="error">
            Could not load format compatibility: {formatsError}{" "}
            <button type="button" className="font-semibold underline" onClick={() => void loadFormats()}>
              Retry
            </button>
          </Alert>
        </div>
      )}

      {/* Engine status strip */}
      {formats && (
        <div className="card mb-5 flex flex-wrap items-center gap-x-5 gap-y-2.5 px-4 py-3 text-xs text-slate-600">
          <span className="inline-flex items-center gap-1.5 font-semibold text-slate-700">
            <Info className="h-3.5 w-3.5 text-brand-600" />
            Engines
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className={`h-2 w-2 rounded-full ${formats.libreoffice_available ? "bg-mint-500" : "bg-rose-500"}`} />
            LibreOffice {formats.libreoffice_available ? "ready" : "unavailable"}
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className={`h-2 w-2 rounded-full ${formats.ocr_available ? "bg-mint-500" : "bg-rose-500"}`} />
            OCR ({formats.ocr_engine}) {formats.ocr_available ? "ready" : "unavailable"}
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className={`h-2 w-2 rounded-full ${formats.grammar_available ? "bg-mint-500" : "bg-slate-300"}`} />
            Grammar AI {formats.grammar_available ? `ready${grammarModel ? ` (${grammarModel})` : ""}` : "offline"}
          </span>
          <span className="ml-auto inline-flex items-center gap-1.5">
            <UploadCloud className="h-3.5 w-3.5" />
            Max upload {maxMb} MB
          </span>
        </div>
      )}

      {/* Step 1: Upload */}
      <section className="card p-5 sm:p-6" aria-label="Upload a file">
        <div className="mb-4 flex items-center gap-2.5">
          <span className="flex h-7 w-7 items-center justify-center rounded-full bg-brand-600 text-xs font-extrabold text-white">1</span>
          <h2 className="text-base font-bold text-ink">Upload your file</h2>
        </div>

        <div
          role="button"
          tabIndex={0}
          onClick={() => !uploading && fileInputRef.current?.click()}
          onKeyDown={(event) => {
            if ((event.key === "Enter" || event.key === " ") && !uploading) {
              event.preventDefault();
              fileInputRef.current?.click();
            }
          }}
          onDragOver={(event) => {
            event.preventDefault();
            if (!uploading) setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          aria-label="Choose or drop a file to convert"
          className={`group relative flex cursor-pointer flex-col items-center justify-center rounded-2xl border-2 border-dashed px-6 py-10 text-center transition-all duration-200 focus-visible:ring-4 focus-visible:ring-brand-200 focus-visible:outline-none ${
            dragging
              ? "border-brand-500 bg-brand-50/80"
              : "border-slate-300 bg-slate-50/60 hover:border-brand-400 hover:bg-brand-50/40"
          } ${uploading ? "pointer-events-none opacity-70" : ""}`}
        >
          <input
            ref={fileInputRef}
            type="file"
            className="sr-only"
            onChange={(event) => void handleFile(event.target.files?.[0])}
            tabIndex={-1}
            aria-label="Choose a file to convert"
          />
          <span
            className={`mb-4 flex h-14 w-14 items-center justify-center rounded-2xl transition ${
              dragging ? "bg-brand-600 text-white" : "bg-white text-brand-600 shadow-soft ring-1 ring-brand-100"
            }`}
          >
            {uploading ? <Spinner className="h-6 w-6" /> : <FileUp className="h-6 w-6" />}
          </span>
          <p className="text-sm font-bold text-ink">
            {uploading ? uploadingLabel : dragging ? "Drop the file to upload it" : "Drag & drop a file here, or click to browse"}
          </p>
          <p className="mt-1.5 max-w-xl text-xs leading-relaxed text-slate-500">
            PDF, DOC/DOCX, TXT, RTF, ODT, PPT/PPTX/ODP, XLS/XLSX/CSV/ODS and JPG/PNG/WEBP/BMP/TIFF · up to {maxMb} MB.
            The file is validated by extension, MIME type and real file signature before processing.
          </p>
        </div>

        {uploadError && (
          <div className="mt-4">
            <Alert kind="error">{uploadError}</Alert>
          </div>
        )}

        {upload && (
          <div className="mt-4 flex flex-col gap-3 rounded-2xl border border-brand-100 bg-brand-50/50 p-4 sm:flex-row sm:items-center">
            <FormatIcon format={upload.input_format} size="lg" />
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-bold text-ink">{upload.original_filename}</p>
              <p className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-slate-600">
                <span className="font-semibold text-brand-700">
                  {upload.input_label} ({upload.input_format.toUpperCase()})
                </span>
                <span aria-hidden="true">·</span>
                <span>{CATEGORY_LABEL[upload.category] ?? upload.category}</span>
                <span aria-hidden="true">·</span>
                <span>{formatBytes(upload.file_size)}</span>
                {upload.mime_type && (
                  <>
                    <span aria-hidden="true">·</span>
                    <span className="truncate">{upload.mime_type}</span>
                  </>
                )}
              </p>
            </div>
            <button
              type="button"
              className="btn btn-secondary btn-sm w-fit"
              onClick={() => {
                setUpload(null);
                setSelectedOutput(null);
                setGrammar(false);
                setConvertError(null);
              }}
            >
              <X className="h-3.5 w-3.5" />
              Remove
            </button>
          </div>
        )}
      </section>

      {/* Step 2: Choose output */}
      {upload && (
        <section className="card mt-5 p-5 sm:p-6" aria-label="Choose output format">
          <div className="mb-1.5 flex items-center gap-2.5">
            <span className="flex h-7 w-7 items-center justify-center rounded-full bg-brand-600 text-xs font-extrabold text-white">2</span>
            <h2 className="text-base font-bold text-ink">Choose an output format</h2>
          </div>
          <p className="mb-4 ml-9.5 text-xs leading-relaxed text-slate-500">
            Only formats genuinely supported from <strong>{upload.input_format.toUpperCase()}</strong> are listed. Each
            option shows the real engine and its limitations.
          </p>

          {routes.length === 0 ? (
            <Alert kind="warning">No conversion outputs are available for this input format.</Alert>
          ) : (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {routes.map((item) => {
                const selected = selectedOutput === item.output_format;
                return (
                  <button
                    key={item.output_format}
                    type="button"
                    onClick={() => pickOutput(item.output_format)}
                    aria-pressed={selected}
                    className={`relative flex cursor-pointer flex-col items-start rounded-2xl border p-4 text-left transition-all duration-200 focus-visible:ring-4 focus-visible:ring-brand-200 focus-visible:outline-none ${
                      selected
                        ? "border-brand-500 bg-brand-50/70 shadow-[0_0_0_3px_rgba(139,92,246,0.14)]"
                        : "border-slate-200 bg-white hover:border-brand-300 hover:bg-brand-50/30"
                    }`}
                  >
                    <div className="mb-2.5 flex w-full items-center gap-2.5">
                      <FormatIcon format={item.output_format} size="sm" />
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-sm font-bold text-ink">{item.output_label}</p>
                        <p className="text-[11px] font-semibold tracking-wide text-slate-400 uppercase">{item.output_format}</p>
                      </div>
                      {selected && <CheckCircle2 className="h-5 w-5 shrink-0 text-brand-600" />}
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {item.requires_ocr && <span className="badge badge-blue">OCR</span>}
                      {item.grammar_supported && <span className="badge badge-purple">AI grammar</span>}
                      {item.editable_output && <span className="badge badge-green">Editable</span>}
                      {!item.engine_available && <span className="badge badge-red">Engine unavailable</span>}
                    </div>
                  </button>
                );
              })}
            </div>
          )}

          {route && (
            <div className="mt-4 rounded-2xl border border-slate-200 bg-slate-50/70 p-4">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm font-bold text-ink">
                  {upload.input_format.toUpperCase()} → {route.output_label}
                </span>
                <span className="badge badge-slate">Engine: {route.engine}</span>
                <LayoutBadge value={route.layout_reconstruction} />
                {route.requires_ocr && <span className="badge badge-blue">OCR required</span>}
                {route.editable_output ? (
                  <span className="badge badge-green">Editable output</span>
                ) : (
                  <span className="badge badge-slate">Non-editable output</span>
                )}
              </div>
              {route.limitations.length > 0 && (
                <ul className="mt-3 space-y-1.5 text-xs leading-relaxed text-slate-600">
                  {route.limitations.map((limitation) => (
                    <li key={limitation} className="flex items-start gap-2">
                      <TriangleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent-500" />
                      <span>{limitation}</span>
                    </li>
                  ))}
                </ul>
              )}
              {!route.engine_available && (
                <div className="mt-3">
                  <Alert kind="error">
                    The engine required for this conversion is not available on the server right now. Choose another
                    output or ask the administrator to check the engine configuration.
                  </Alert>
                </div>
              )}
            </div>
          )}

          {route && route.grammar_supported && (
            <div className="mt-4 rounded-2xl border border-brand-100 bg-brand-50/40 p-4">
              <label className={`flex items-start gap-3 ${grammarAvailable ? "cursor-pointer" : "cursor-not-allowed opacity-70"}`}>
                <input
                  type="checkbox"
                  className="mt-0.5 h-4 w-4 rounded"
                  checked={grammar && grammarAvailable}
                  disabled={!grammarAvailable}
                  onChange={(event) => setGrammar(event.target.checked)}
                />
                <span className="min-w-0">
                  <span className="flex items-center gap-1.5 text-sm font-bold text-ink">
                    <Wand2 className="h-4 w-4 text-brand-600" />
                    Improve English grammar with AI
                    <span className="badge badge-purple">Optional</span>
                  </span>
                  <span className="mt-1 block text-xs leading-relaxed text-slate-600">
                    Only extracted natural-language text (sentences, paragraphs, slide text) is sent to the configured
                    language model for correction. Numbers, formulas, dates and spreadsheet values are never sent and
                    never rewritten. The result is validated before it is placed back into the document.
                  </span>
                  {!grammarAvailable && (
                    <span className="mt-2 block rounded-xl bg-white/80 px-3 py-2 text-xs text-accent-800 ring-1 ring-accent-200">
                      AI grammar correction is unavailable right now{grammarReason ? `: ${grammarReason}` : "."} You can
                      still convert without it.
                    </span>
                  )}
                </span>
              </label>
            </div>
          )}

          {convertError && (
            <div className="mt-4">
              <Alert kind="error">{convertError}</Alert>
            </div>
          )}

          <div className="mt-5 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <p className="flex items-center gap-1.5 text-xs text-slate-500">
              <ShieldAlert className="h-3.5 w-3.5 text-slate-400" />
              Conversions run on the server and real output files are kept only in your private storage.
            </p>
            <button
              type="button"
              className="btn btn-primary min-w-44"
              disabled={!route || !route.engine_available || starting}
              onClick={() => void handleConvert()}
            >
              {starting ? <Spinner className="h-4 w-4" /> : <Sparkles className="h-4 w-4" />}
              {starting ? "Starting conversion…" : "Convert now"}
            </button>
          </div>
        </section>
      )}

      {/* Step 3: Active job */}
      {active && (
        <section className="card mt-5 p-5 sm:p-6" aria-label="Conversion status">
          <div className="mb-4 flex items-center gap-2.5">
            <span className="flex h-7 w-7 items-center justify-center rounded-full bg-brand-600 text-xs font-extrabold text-white">3</span>
            <h2 className="text-base font-bold text-ink">Conversion status</h2>
          </div>

          <div className="flex flex-col gap-4 sm:flex-row sm:items-start">
            <FormatIcon format={active.output_format} size="lg" />
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <p className="text-sm font-bold text-ink">
                  {active.original_filename}
                  <span className="mx-1.5 font-normal text-slate-400">→</span>
                  {active.output_format.toUpperCase()}
                </p>
                <StatusBadge status={active.status} />
                <ConvertedBadges conversion={active} />
              </div>

              {(active.status === "uploaded" || active.status === "processing") && (
                <div className="mt-3.5">
                  <div className="mb-1.5 flex items-center justify-between text-xs font-semibold text-slate-600">
                    <span className="inline-flex items-center gap-1.5">
                      <LoaderCircle className="h-3.5 w-3.5 animate-spin text-brand-600" />
                      {active.stage ?? "Queued for processing"}
                    </span>
                    <span>{Math.round(active.progress)}%</span>
                  </div>
                  <ProgressBar value={active.progress} />
                  <p className="mt-2 text-xs text-slate-500">
                    Real conversion can take a little while for large files, OCR or first-time engine start-up. You can
                    keep this page open; status updates automatically.
                  </p>
                </div>
              )}

              {active.status === "completed" && (
                <div className="mt-3">
                  <Alert kind="success">
                    <span className="font-semibold">{active.output_filename ?? "Your file"} is ready.</span>{" "}
                    {active.output_size ? `Size: ${formatBytes(active.output_size)}.` : ""}{" "}
                    {active.engine ? `Engine: ${formatEngineName(active.engine)}.` : ""}
                  </Alert>
                </div>
              )}

              {active.status === "failed" && (
                <div className="mt-3">
                  <Alert kind="error">
                    <span className="font-semibold">Conversion failed.</span>{" "}
                    {active.error_message ?? "The server could not complete this conversion. No output file was produced."}
                  </Alert>
                </div>
              )}

              {active.warning_message && (
                <div className="mt-3">
                  <Alert kind="warning">{active.warning_message}</Alert>
                </div>
              )}
            </div>

            {active.status === "completed" && (
              <div className="flex shrink-0 flex-wrap items-center gap-2">
                {canReviewOcr(active) && (
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => setReviewing(active)}
                  >
                    <Eye className="h-4 w-4" />
                    Review OCR
                  </button>
                )}
                {active.download_url && (
                  <button
                    type="button"
                    className="btn btn-primary shrink-0"
                    disabled={downloadingId === active.id}
                    onClick={() => void handleDownload(active)}
                  >
                    {downloadingId === active.id ? <Spinner className="h-4 w-4" /> : <Download className="h-4 w-4" />}
                    Download result
                  </button>
                )}
              </div>
            )}
          </div>
        </section>
      )}

      {reviewing && (
        <div id="ocr-review-panel">
          <OCRReviewPanel
            conversion={reviewing}
            onClose={() => setReviewing(null)}
            onSaved={(updated) => {
              applyStatus(updated);
              setReviewing(updated);
            }}
          />
        </div>
      )}

      {/* History */}
      <section className="card mt-8 overflow-hidden" aria-label="Conversion history">
        <div className="flex flex-col gap-3 border-b border-slate-100 px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-2.5">
            <History className="h-5 w-5 text-brand-600" />
            <div>
              <h2 className="text-base font-bold text-ink">Conversion history</h2>
              <p className="text-xs text-slate-500">
                {history ? pluralize(history.total, "saved conversion") : "Your processed documents"}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <div className="inline-flex rounded-xl bg-slate-100 p-1" role="tablist" aria-label="Filter conversions">
              {FILTERS.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  role="tab"
                  aria-selected={filter === item.id}
                  onClick={() => setFilter(item.id)}
                  className={`cursor-pointer rounded-lg px-3 py-1.5 text-xs font-bold transition ${
                    filter === item.id ? "bg-white text-brand-700 shadow-sm" : "text-slate-500 hover:text-slate-800"
                  }`}
                >
                  {item.label}
                </button>
              ))}
            </div>
            <button
              type="button"
              className="btn-icon"
              onClick={() => void loadHistory(filter)}
              aria-label="Refresh conversion history"
              disabled={historyLoading}
            >
              {historyLoading ? <Spinner className="h-4 w-4" /> : <RefreshCw className="h-4 w-4" />}
            </button>
          </div>
        </div>

        {historyError && (
          <div className="p-5">
            <Alert kind="error">{historyError}</Alert>
          </div>
        )}

        {!history && historyLoading && !historyError && (
          <div className="flex items-center justify-center gap-2 py-14 text-sm text-slate-500">
            <Spinner className="h-5 w-5 text-brand-600" />
            Loading history…
          </div>
        )}

        {history && history.items.length === 0 && !historyError && (
          <EmptyState
            icon={<ArrowLeftRight className="h-6 w-6" />}
            title={filter === "all" ? "No conversions yet" : `No ${filter} conversions`}
            description={
              filter === "all"
                ? "Upload a file above and convert it — completed and failed jobs will be listed here."
                : "Try a different filter or start a new conversion."
            }
            className="py-14"
          />
        )}

        {history && history.items.length > 0 && (
          <ul className="divide-y divide-slate-100">
            {history.items.map((conv) => (
              <li key={conv.id} className="flex flex-col gap-3 px-5 py-4 transition hover:bg-slate-50/60 sm:flex-row sm:items-center">
                <FormatIcon format={conv.output_format} size="md" />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                    <p className="truncate text-sm font-bold text-ink">{conv.original_filename}</p>
                    <span className="text-xs text-slate-400">
                      {conv.input_format.toUpperCase()} → {conv.output_format.toUpperCase()}
                    </span>
                  </div>
                  <div className="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs text-slate-500">
                    <StatusBadge status={conv.status} />
                    <span className="inline-flex items-center gap-1">
                      <Clock3 className="h-3 w-3" />
                      {formatDate(conv.completed_at ?? conv.created_at)}
                    </span>
                    {conv.output_size ? <span>{formatBytes(conv.output_size)}</span> : null}
                    <ConvertedBadges conversion={conv} />
                    {conv.engine && <span className="text-slate-400">Engine: {formatEngineName(conv.engine)}</span>}
                  </div>
                  {conv.status === "failed" && conv.error_message && (
                    <p className="mt-1.5 flex items-start gap-1.5 text-xs leading-relaxed text-rose-600">
                      <CircleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                      {conv.error_message}
                    </p>
                  )}
                  {conv.warning_message && conv.status === "completed" && (
                    <p className="mt-1.5 text-xs leading-relaxed text-accent-700">{conv.warning_message}</p>
                  )}
                </div>
                <div className="flex shrink-0 items-center gap-1.5">
                  {canReviewOcr(conv) && (
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => setReviewing(conv)}
                      aria-label={`Review OCR for ${conv.original_filename}`}
                      title="Review OCR confidence and edit uncertain cells"
                    >
                      <Eye className="h-3.5 w-3.5" />
                      Review
                    </button>
                  )}
                  {conv.status === "completed" && conv.download_url && (
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => void handleDownload(conv)}
                      disabled={downloadingId === conv.id}
                    >
                      {downloadingId === conv.id ? <Spinner className="h-3.5 w-3.5" /> : <Download className="h-3.5 w-3.5" />}
                      Download
                    </button>
                  )}
                  {conv.status !== "uploaded" && conv.status !== "processing" && (
                    <button
                      type="button"
                      className="btn-icon hover:bg-rose-50 hover:text-rose-600"
                      onClick={() => setDeleting(conv)}
                      aria-label={`Delete conversion record for ${conv.original_filename}`}
                      title="Delete record"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      <div className="mt-5 flex items-start gap-2 rounded-2xl border border-slate-200 bg-white/70 px-4 py-3 text-xs leading-relaxed text-slate-500">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" />
        <p>
          Conversions use real engines on the server (LibreOffice, PyMuPDF, python-docx, python-pptx, openpyxl, Pillow
          and OCR). Complex layouts, formulas, fonts and scanned images have documented limits shown above. When an
          output cannot be produced faithfully you receive a clear failure reason instead of a broken file.
        </p>
      </div>

      <ConfirmDialog
        open={deleting !== null}
        title="Delete conversion record?"
        message={
          <>
            This permanently removes the record and its output file for{" "}
            <strong className="text-ink">{deleting?.original_filename}</strong>. Your original uploaded file is not kept
            after conversion.
          </>
        }
        confirmLabel="Delete record"
        busy={deleteBusy}
        onConfirm={() => void handleDelete()}
        onClose={() => setDeleting(null)}
      />
    </div>
  );
}
