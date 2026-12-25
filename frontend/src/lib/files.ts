import type { FormatCategory } from "./types";

export type FileTone = "document" | "pdf" | "spreadsheet" | "presentation" | "image" | "text" | "archive";

const IMAGE_FORMATS = new Set(["jpg", "jpeg", "png", "webp", "bmp", "tiff", "tif", "gif"]);
const SPREADSHEET_FORMATS = new Set(["xls", "xlsx", "csv", "ods"]);
const PRESENTATION_FORMATS = new Set(["ppt", "pptx", "odp"]);
const DOCUMENT_FORMATS = new Set(["doc", "docx", "odt", "rtf", "txt", "pdf"]);

export function normalizeFormat(format: string | null | undefined): string {
  const value = (format ?? "").trim().toLowerCase().replace(/^\./, "");
  if (value === "jpeg") return "jpg";
  if (value === "tif") return "tiff";
  return value || "file";
}

export function formatFromFilename(filename: string): string {
  const parts = filename.toLowerCase().split(".");
  if (parts.length < 2) return "file";
  return normalizeFormat(parts[parts.length - 1]);
}

export function categoryOf(format: string): FormatCategory {
  const fmt = normalizeFormat(format);
  if (IMAGE_FORMATS.has(fmt)) return "image";
  if (SPREADSHEET_FORMATS.has(fmt)) return "spreadsheet";
  if (PRESENTATION_FORMATS.has(fmt)) return "presentation";
  return "document";
}

export function toneOf(format: string): FileTone {
  const fmt = normalizeFormat(format);
  if (fmt === "pdf") return "pdf";
  if (IMAGE_FORMATS.has(fmt)) return "image";
  if (SPREADSHEET_FORMATS.has(fmt)) return "spreadsheet";
  if (PRESENTATION_FORMATS.has(fmt)) return "presentation";
  if (fmt === "txt" || fmt === "rtf" || fmt === "md") return "text";
  if (DOCUMENT_FORMATS.has(fmt)) return "document";
  return "archive";
}

export const TONE_STYLES: Record<FileTone, { chip: string; icon: string }> = {
  document: { chip: "bg-sky-50 text-sky-600 ring-sky-100", icon: "text-sky-600" },
  pdf: { chip: "bg-rose-50 text-rose-600 ring-rose-100", icon: "text-rose-600" },
  spreadsheet: { chip: "bg-mint-50 text-mint-700 ring-mint-100", icon: "text-mint-700" },
  presentation: { chip: "bg-accent-50 text-accent-600 ring-accent-100", icon: "text-accent-600" },
  image: { chip: "bg-brand-50 text-brand-600 ring-brand-100", icon: "text-brand-600" },
  text: { chip: "bg-slate-100 text-slate-600 ring-slate-200", icon: "text-slate-600" },
  archive: { chip: "bg-slate-100 text-slate-600 ring-slate-200", icon: "text-slate-600" },
};
