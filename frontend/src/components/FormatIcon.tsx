import { File, FileSpreadsheet, FileText, Image as ImageIcon, Presentation } from "lucide-react";
import { TONE_STYLES, categoryOf, normalizeFormat, toneOf } from "../lib/files";

const SIZES = {
  sm: { chip: "h-8 w-8 rounded-lg", icon: "h-4 w-4" },
  md: { chip: "h-10 w-10 rounded-xl", icon: "h-5 w-5" },
  lg: { chip: "h-12 w-12 rounded-2xl", icon: "h-6 w-6" },
} as const;

export function FormatIcon({
  format,
  size = "md",
  className = "",
}: {
  format: string | null | undefined;
  size?: keyof typeof SIZES;
  className?: string;
}) {
  const fmt = normalizeFormat(format);
  const category = categoryOf(fmt);
  const tone = toneOf(fmt);
  const dims = SIZES[size];
  const Icon =
    tone === "spreadsheet"
      ? FileSpreadsheet
      : tone === "presentation"
        ? Presentation
        : tone === "image"
          ? ImageIcon
          : category === "document" && (fmt === "pdf" || fmt === "doc" || fmt === "docx" || fmt === "odt" || fmt === "rtf")
            ? FileText
            : fmt === "txt"
              ? FileText
              : File;
  return (
    <span
      className={`inline-flex shrink-0 items-center justify-center ring-1 ring-inset ${TONE_STYLES[tone].chip} ${dims.chip} ${className}`}
      title={fmt.toUpperCase()}
    >
      <Icon className={dims.icon} aria-hidden="true" />
    </span>
  );
}
