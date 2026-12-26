export interface User {
  id: number;
  full_name: string;
  email: string;
  created_at: string;
  vault_configured: boolean;
}

export interface AuthResponse {
  user: User;
  access_token: string;
  token_type: string;
}

export type FormatCategory = "document" | "presentation" | "spreadsheet" | "image";

export interface FormatInfo {
  id: string;
  label: string;
  category: FormatCategory;
  extensions: string[];
}

export interface Compatibility {
  input_format: string;
  output_format: string;
  output_label: string;
  engine: string;
  engine_available: boolean;
  requires_ocr: boolean;
  grammar_supported: boolean;
  layout_reconstruction: "preserved" | "approximate" | "not_applicable";
  editable_output: boolean;
  limitations: string[];
}

export interface FormatsResponse {
  inputs: FormatInfo[];
  outputs: FormatInfo[];
  compatibility: Compatibility[];
  max_upload_mb: number;
  grammar_available: boolean;
  grammar_unavailable_reason: string | null;
  grammar_model: string | null;
  ocr_engine: string;
  ocr_available: boolean;
  libreoffice_available: boolean;
  engines: Record<string, boolean>;
}

export interface UploadResponse {
  upload_id: string;
  original_filename: string;
  input_format: string;
  input_label: string;
  category: FormatCategory;
  file_size: number;
  mime_type: string | null;
  compatibility: Compatibility[];
  grammar_available: boolean;
  grammar_unavailable_reason: string | null;
}

export interface OCRRegion {
  index: number;
  text: string;
  raw_text?: string;
  spacing_restored?: boolean;
  confidence: number;
  low_confidence: boolean;
  box: number[];
}

export interface OCRBlockMeta {
  index: number;
  kind: string;
  text: string;
  ocr_text: string;
  corrected: boolean;
  confidence: number;
  low_confidence: boolean;
}

export interface OCRTableCell {
  row_index?: number;
  column_index?: number;
  bbox?: number[] | null;
  row_span?: number;
  col_span?: number;
  merged?: boolean;
  covered_by_merge?: boolean;
  alignment?: string;
  text: string;
  ocr_text: string;
  grammar_text?: string | null;
  engine_raw_text?: string | null;
  confidence: number | null;
  low_confidence: boolean;
  reviewed: boolean;
  edited: boolean;
}

export interface OCRMergedCell {
  row: number;
  column: number;
  row_span: number;
  col_span: number;
  bbox?: number[] | null;
}

export interface OCRTableMeta {
  index: number;
  id?: string;
  source: string;
  sheet_name?: string;
  bbox: number[];
  row_count?: number;
  column_count?: number;
  merged_cells?: OCRMergedCell[];
  rows: OCRTableCell[][];
  confidence_matrix: (number | null)[][];
  low_confidence_cells: number;
}

export interface OCRLayoutElement {
  id?: string;
  kind: string;
  subtype?: string;
  bbox: number[];
  confidence?: number;
  method?: string;
  note?: string;
  table_index?: number;
  block_index?: number;
  rows?: number;
  columns?: number;
  merged_cells?: number;
  source?: string;
}

export interface OCRReviewSummary {
  edited?: boolean;
  reviewed_cells?: number;
  applied_edits?: number;
  updated_at?: string;
}

export interface OCRMetadata {
  version: number;
  output_format: string;
  engine: string;
  confidence_threshold: number;
  confidence_note?: string;
  average_confidence: number;
  low_confidence_region_ratio: number;
  total_regions: number;
  low_confidence_regions: number;
  total_cells: number;
  low_confidence_cells: number;
  preprocessing: {
    strategy?: string;
    orientation_angle?: number;
    skew_angle?: number;
    upscale_factor?: number;
    input_size?: number[];
    prepared_size?: number[];
    [key: string]: unknown;
  };
  image: {
    original_width: number;
    original_height: number;
    prepared_width: number;
    prepared_height: number;
  };
  regions: OCRRegion[];
  blocks: OCRBlockMeta[];
  tables: OCRTableMeta[];
  layout: Array<{ kind: string; index: number }>;
  layout_elements?: OCRLayoutElement[];
  corrections: Record<string, unknown>;
  warnings: string[];
  review?: OCRReviewSummary;
  source_image_url?: string;
}

export interface OCRCellEditPayload {
  table_index: number;
  row: number;
  column: number;
  text: string;
}

export type ConversionStatus = "uploaded" | "processing" | "completed" | "failed";

export interface Conversion {
  id: number;
  original_filename: string;
  input_format: string;
  output_format: string;
  output_filename: string | null;
  output_size: number | null;
  grammar_correction_enabled: boolean;
  status: ConversionStatus;
  progress: number;
  stage: string | null;
  engine: string | null;
  ocr_used: boolean;
  error_message: string | null;
  warning_message: string | null;
  ocr_metadata?: OCRMetadata | null;
  created_at: string;
  completed_at: string | null;
  download_url: string | null;
}

export interface ConversionList {
  items: Conversion[];
  total: number;
}

export interface Task {
  id: number;
  checklist_id: number;
  title: string;
  description: string | null;
  is_completed: boolean;
  created_at: string;
  updated_at: string;
}

export interface ChecklistSummary {
  id: number;
  title: string;
  description: string | null;
  task_count: number;
  completed_count: number;
  progress: number;
  created_at: string;
  updated_at: string;
}

export interface ChecklistDetail extends ChecklistSummary {
  tasks: Task[];
}

export interface ChecklistList {
  items: ChecklistSummary[];
  total: number;
}

export interface VaultStatus {
  configured: boolean;
  unlocked: boolean;
  auto_lock_minutes: number | null;
  expires_at: string | null;
  encryption_algorithm: string | null;
  kdf: string | null;
}

export interface Folder {
  id: number;
  folder_name: string;
  parent_folder_id: number | null;
  created_at: string;
  updated_at: string;
}

export interface FolderList {
  folders: Folder[];
  vault: VaultStatus;
}

export interface StoredFile {
  id: number;
  original_filename: string;
  file_format: string;
  mime_type: string;
  file_size: number;
  folder_id: number | null;
  encrypted: boolean;
  created_at: string;
  updated_at: string;
  download_url: string;
}

export interface Breadcrumb {
  id: number | null;
  folder_name: string;
}

export interface FileList {
  folder_id: number | null;
  breadcrumbs: Breadcrumb[];
  folders: Folder[];
  files: StoredFile[];
  total_files: number;
  total_size: number;
  vault: VaultStatus;
  search: string | null;
  sort: string;
  order: string;
}

export interface ActivityItem {
  id: string;
  kind: "conversion" | "checklist" | "file";
  title: string;
  detail: string;
  timestamp: string;
  status: string | null;
  link: string | null;
}

export interface DashboardStats {
  documents_converted: number;
  conversions_failed: number;
  checklists: number;
  tasks_pending: number;
  tasks_completed: number;
  stored_files: number;
  storage_bytes: number;
}

export interface DashboardSummary {
  user: User;
  stats: DashboardStats;
  recent_activity: ActivityItem[];
  recent_documents: Conversion[];
}
