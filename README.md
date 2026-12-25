# SmartReport AI

SmartReport AI is a full-stack workspace for real document conversion, checklist management, and password-protected encrypted file storage.

- **Frontend:** React 19 + TypeScript + Vite 8 + Tailwind CSS 4 (`frontend/`)
- **Backend:** FastAPI + SQLAlchemy 2 + Alembic + PostgreSQL + PyJWT + Argon2id + cryptography (`backend/`)
- **No mock data, demo jobs, or simulated success states.** Conversions run real engines; the dashboard is computed from the signed-in user's real rows; vault downloads decrypt the real AES-256-GCM blobs.

---

## Quick start (local Windows machine used for development)

Prerequisites already present in this workspace: Python 3.12 virtualenv at `backend/.venv`, Node.js/npm, bundled PostgreSQL binaries via `pgserver`, and LibreOffice under `%LOCALAPPDATA%\Programs\LibreOffice2`.

### 1. Start PostgreSQL on `127.0.0.1:55432`

The local cluster lives in `.pgdata` (trust authentication, bound to localhost only).

```powershell
$bin  = (Resolve-Path 'backend\.venv\Lib\site-packages\pgserver\pginstall\bin').Path
$data = (Resolve-Path '.pgdata').Path
& (Join-Path $bin 'pg_ctl.exe') -D $data -o '-p 55432 -h 127.0.0.1' -l (Join-Path (Get-Location).Path 'pgdata.log') -w start
& (Join-Path $bin 'pg_isready.exe') -h 127.0.0.1 -p 55432
```

First-time cluster setup on a new machine (only if `.pgdata` does not exist):

```powershell
$bin = (Resolve-Path 'backend\.venv\Lib\site-packages\pgserver\pginstall\bin').Path
& (Join-Path $bin 'initdb.exe') -D .pgdata -U postgres -A trust -E UTF8
& (Join-Path $bin 'pg_ctl.exe') -D .pgdata -o '-p 55432 -h 127.0.0.1' -l pgdata.log -w start
& (Join-Path $bin 'createdb.exe') -h 127.0.0.1 -p 55432 -U postgres smartreport
& (Join-Path $bin 'createdb.exe') -h 127.0.0.1 -p 55432 -U postgres smartreport_test
```

Alternative with Docker: `docker compose up -d db` exposes PostgreSQL on `5432`; update `DATABASE_URL` to `postgresql+psycopg://smartreport:smartreport@127.0.0.1:5432/smartreport` and create a matching `smartreport_test` database for tests.

### 2. Configure and start the backend

```powershell
# From the project root; .env is already present in this workspace.
# On a new checkout: Copy-Item .env.example .env and set a strong SECRET_KEY.

cd backend
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### 3. Build the frontend (served by FastAPI)

```powershell
cd frontend
npm install
npm run build
```

FastAPI serves `frontend/dist` with SPA history fallback **if the build exists when uvicorn starts**. Rebuild and restart uvicorn after frontend changes. For frontend development with hot reload instead:

```powershell
cd frontend
npm run dev        # http://localhost:5173, proxies /api to 127.0.0.1:8000
```

### Links

- **App (production build served by FastAPI):** <http://127.0.0.1:8000>
- **Frontend dev server (optional):** <http://localhost:5173>
- **API docs (development only):** <http://127.0.0.1:8000/docs>
- **Health check:** <http://127.0.0.1:8000/api/health>

Open the app, choose **Create account**, and register. All modules are available from the sidebar after login.

---

## What is implemented

### Authentication & account security

- Register, login, logout, current-user lookup (`/api/auth/*`).
- Passwords hashed with **Argon2id** (`argon2-cffi`); no plaintext passwords stored.
- Signed JWT in an **HttpOnly** `SameSite=Lax` cookie (`smartreport_token`) and also accepted as `Authorization: Bearer ...`.
- `token_version` is bumped on logout and password change, invalidating previously issued tokens.
- Profile full-name edit and password change endpoints.
- Per-user ownership checks on every conversion, checklist, task, folder, file, and vault operation.
- Sliding-window **per-IP rate limits** on register, login, converter upload/convert, vault setup/unlock, and file upload.
- Generic 500 responses, sanitized validation messages, security headers (CSP on the SPA, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`; HSTS when `ENVIRONMENT=production`). No internal paths or secrets are returned in API errors.
- Optional ClamAV INSTREAM scanning (`CLAMAV_ENABLED=true`); disabled by default. If enabled and unreachable, uploads fail closed.

### Dashboard

- Welcome header with the signed-in user's first name.
- Exactly three primary module cards: Universal Converter, Smart Checklists, Secure Storage.
- Live stats computed from the database (converted/failed counts, checklists, tasks completed/pending, stored file count and bytes).
- Real recent activity (conversions, checklist updates, uploads) and recent documents with their actual statuses.
- Honest empty states such as "No documents processed yet." and "Nothing here yet".

### Universal Document Converter

- 18 input formats: PDF, DOC, DOCX, TXT, RTF, ODT, PPT, PPTX, ODP, XLS, XLSX, CSV, ODS, JPG/JPEG, PNG, WEBP, BMP, TIFF.
- 12 output formats: PDF, DOCX, PPTX, XLSX, CSV, TXT, RTF, JPG, PNG, WEBP, ODT, ODS.
- **88 compatibility routes**, all declared in one central registry (`backend/app/converters/registry.py`) and exposed through `GET /api/converter/formats`. The UI only offers outputs that have a real implementation.
- Upload validation by extension, claimed MIME type, real file signature (`filetype` plus format probes), and size limit (`MAX_UPLOAD_SIZE_MB`, default 50 MB).
- Conversion lifecycle: `uploaded` → `processing` → `completed` / `failed`, with honest failure messages and real download only for completed outputs.
- Conversion history with status filter, deletion, and output cleanup; stale/interrupted jobs are marked failed on startup and temp files are cleaned.

#### Route matrix

| Input | Supported outputs |
|---|---|
| PDF | DOCX, XLSX, TXT, JPG, PNG, WEBP |
| DOC | PDF, DOCX, TXT, RTF, ODT |
| DOCX | PDF, TXT, RTF, ODT |
| TXT | PDF, DOCX, RTF, ODT |
| RTF | PDF, DOCX, TXT, ODT |
| ODT | PDF, DOCX, TXT, RTF |
| PPT | PDF, DOCX, PPTX, TXT |
| PPTX | PDF, DOCX, TXT |
| ODP | PDF, DOCX, PPTX, TXT |
| XLS | PDF, XLSX, CSV, ODS |
| XLSX | PDF, CSV, ODS |
| CSV | PDF, XLSX, ODS |
| ODS | PDF, XLSX, CSV |
| JPG / PNG / WEBP / BMP / TIFF | PDF, DOCX, PPTX, XLSX, TXT, plus compatible image formats among JPG, PNG, WEBP |

#### Engines and real capabilities

- **LibreOffice** headless (`soffice`) for office document/ presentation/ spreadsheet conversions, auto-detected from `LIBREOFFICE_PATH`, `PATH`, and common Windows/Linux/macOS install locations. Each job gets a throwaway profile seeded from a clean app-generated warm-up template (so jobs stay isolated and start faster); timed-out jobs have their full process tree terminated and temporary profiles removed.
- **PyMuPDF** for PDF → TXT, PDF → DOCX (layout is necessarily approximate), PDF → XLSX (ruled tables only), and single-page PDF → JPG/PNG/WEBP at 180 DPI.
- **python-docx / python-pptx / openpyxl** for editable DOCX, PPTX, and XLSX generation and extraction. DOCX → TXT reads paragraphs and table cell text directly with python-docx; other document formats are first normalised to DOCX through LibreOffice.
- **Pillow + OpenCV** for image conversion/OCR preprocessing.
- **OCR:** adapter prefers **PaddleOCR** when installed and falls back to **RapidOCR** (PP-OCR ONNX models on ONNX Runtime). On this machine PaddleOCR is not installed; RapidOCR is the active, tested engine (`OCR_ENGINE=auto` reports `rapid`). Image → TXT/DOCX/PPTX/XLSX use real OCR. Image → XLSX writes real spreadsheet cells from detected tables and fails honestly when no table is detected.
- CSV → XLSX/XLSX-conversions preserve leading-zero values as text and avoid turning imported text into executable formulas.
- Spreadsheet → CSV exports formulas using cached results when available, otherwise exports the formula text with a warning (`warning_message`). Only the active worksheet is exported.

#### Optional AI grammar correction

- Uses any **OpenAI-compatible** `/chat/completions` endpoint. Defaults to local Ollama at `http://127.0.0.1:11434/v1` with model `llama3.2:3b` and API key `ollama`.
- Only extracted natural-language segments (paragraphs, list items, slide text, and non-formula text spreadsheet cells) are sent — never whole files.
- Numbers, formulas, dates, booleans, and formula-like cell strings are never sent and never modified; desktop/office structure is preserved around the corrected text.
- If AI is disabled, unreachable, rejects the key, or the model is not available, the UI shows the honest reason and the conversion request with `grammar_correction=true` fails cleanly with a clear error (or is rejected before starting) rather than silently succeeding.
- Startup can work without an LLM when `LLM_ENABLED=false`.

### Smart Checklists

- Multiple checklists per user: create, list with progress, view, edit title/description, delete.
- Tasks per checklist: add, edit, toggle complete, delete.
- Server-computed progress (`completed / total`, percentage) and task counts; filters for all/pending/completed tasks.
- Updates persisted in PostgreSQL.

### Secure Storage (encrypted vault)

- Per-user vault password setup, unlock, manual lock, and sliding **auto-lock after inactivity** (configurable 1–120 minutes, default 15).
- Vault password is verified against an **Argon2id** verifier.
- File encryption key: 32 bytes derived from the vault password via **Argon2id** with a per-user random salt; the key is held **only in server process memory** while unlocked and discarded on lock, auto-lock, or restart.
- Each stored file is encrypted with **AES-256-GCM**, a fresh 96-bit random nonce, and AAD binding `user:{user_id}:file:{file_uuid}` so blobs cannot be swapped or tampered with undetected.
- Blob format: `SRV1 || nonce(12) || ciphertext || GCM tag(16)` under `uploads/vault/{user_id}/{uuid}.enc`.
- Private folder tree per user with breadcrumbs; create, rename, recursive delete (deleting a folder also deletes nested folders/files and their encrypted blobs).
- File upload (validated, encrypted before writing to disk), authenticated download, rename (must keep the same normalized extension), move between folders/root, delete, global search, and sort by date/name/size ascending/descending.
- Duplicate names in the same folder are rejected with `409` (moving into a folder with a duplicate name de-duplicates automatically).
- Vault API status codes: `409` vault not configured, `423` vault locked, `401` incorrect vault password.

---

## Project structure

```text
SmartReport-AI/
├─ backend/
│  ├─ alembic/                 # migration environment + 0001_initial_schema.py
│  ├─ app/
│  │  ├─ api/                  # auth, dashboard, converter, checklists, vault, files, health
│  │  ├─ core/                 # settings, JWT/password hashing, rate limiting, ClamAV scanning
│  │  ├─ converters/           # registry, pipeline, office/pdf/spreadsheet/image/OCR ops
│  │  ├─ database/             # SQLAlchemy engine/session/base
│  │  ├─ models/               # users, conversions, checklists, storage/vault
│  │  ├─ ocr/                  # OCR adapter, preprocessing, layout, table detection
│  │  ├─ schemas/              # Pydantic request/response models
│  │  ├─ services/             # conversion lifecycle, grammar AI, LibreOffice wrapper, file detection
│  │  ├─ storage/              # encrypted file service + AES-256-GCM vault/key cache
│  │  └─ main.py               # FastAPI app, middleware, error handlers, SPA fallback
│  ├─ tests/                   # pytest suite (47 tests)
│  ├─ requirements.txt
│  └─ alembic.ini
├─ frontend/
│  ├─ src/
│  │  ├─ components/           # layout, sidebar, auth shell, UI primitives, format icons
│  │  ├─ context/              # AuthContext, ToastContext
│  │  ├─ lib/                  # typed API client, shared types, formatting helpers
│  │  └─ pages/                # Landing, Login, Register, Dashboard, Converter, Checklists,
│  │                           # ChecklistDetail, Storage, VaultUnlock, Profile, NotFound
│  ├─ package.json
│  └─ vite.config.ts
├─ .env.example                # configuration template
├─ docker-compose.yml          # optional PostgreSQL 16 service
└─ README.md
```

Runtime directories `uploads/` (converter uploads/outputs, encrypted vault blobs) and `temporary/` are created automatically and ignored by git.

---

## Configuration

Copy `.env.example` to `.env` and adjust. Key variables:

| Variable | Default | Notes |
|---|---|---|
| `SECRET_KEY` | dev fallback | **Required strong random value in production** (startup refuses the default when `ENVIRONMENT=production`). |
| `ENVIRONMENT` | `development` | `production` hides API docs and adds HSTS. |
| `DATABASE_URL` | `postgresql+psycopg://postgres:postgres@127.0.0.1:55432/smartreport` | Must match the PostgreSQL instance you start. |
| `COOKIE_SECURE` | `false` | Set `true` behind HTTPS. |
| `CORS_ORIGINS` | localhost dev origins | Comma-separated allowed origins. |
| `MAX_UPLOAD_SIZE_MB` | `50` | Converter upload limit. |
| `MAX_STORAGE_FILE_SIZE_MB` / `STORAGE_QUOTA_MB` | `100` / `1024` | Vault file and per-user storage limits. |
| `LIBREOFFICE_PATH` | auto-detected | Set explicitly if `soffice` is elsewhere. |
| `OCR_ENGINE` | `auto` | `auto` prefers PaddleOCR then RapidOCR; `paddle` or `rapid` force one engine. |
| `LLM_ENABLED` | `true` | Set `false` to disable AI grammar correction server-side. |
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | Ollama defaults | Any OpenAI-compatible provider can be used. |
| `VAULT_AUTO_LOCK_MINUTES` | `15` | Default inactivity lock window (clamped 1–120). |
| `RATE_LIMIT_ENABLED` | `true` | In-memory sliding-window limiter. |
| `CLAMAV_ENABLED` | `false` | Optional fail-closed ClamAV scan. |

Never commit `.env`; `.gitignore` excludes it.

---

## API summary

All routes are under `/api` and require authentication except register/login/health. Unauthenticated requests receive `401`; unknown/deleted/other users' resources return `404` where appropriate.

| Area | Endpoints |
|---|---|
| Health | `GET /api/health` |
| Auth | `POST /api/auth/register`, `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me`, `PUT /api/auth/profile`, `POST /api/auth/change-password` |
| Dashboard | `GET /api/dashboard/summary` |
| Converter | `GET /api/converter/formats`, `GET /api/converter/compatibility`, `POST /api/converter/upload`, `POST /api/converter/convert`, `GET /api/converter/history`, `GET /api/converter/status/{id}`, `GET /api/converter/download/{id}`, `DELETE /api/converter/history/{id}` |
| Checklists | `GET/POST /api/checklists`, `GET/PUT/DELETE /api/checklists/{id}`, `POST /api/checklists/{id}/tasks`, `PUT/PATCH/DELETE /api/tasks/{id}` |
| Vault | `GET /api/vault/status`, `POST /api/vault/setup`, `POST /api/vault/unlock`, `POST /api/vault/lock`, `PUT /api/vault/settings` |
| Files & folders | `GET /api/files` (filters `folder_id`, `search`, `sort`, `order`), `POST /api/files`, `GET /api/files/{id}`, `GET /api/files/{id}/download`, `PUT /api/files/{id}`, `DELETE /api/files/{id}`, `GET /api/folders`, `POST /api/folders`, `PUT /api/folders/{id}`, `DELETE /api/folders/{id}` |

Interactive OpenAPI docs are available at `/docs` in development only.

---

## Testing

Backend tests use a separate `smartreport_test` PostgreSQL database and exercise real engines (no mocked conversion/OCR/LLM/vault results):

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
```

Latest full run (2026-12-25): **51 passed in 456.46s (0:07:36)**, recorded in `backend/tests/last-run.log`.

Coverage includes:

- `test_auth.py` — registration/login/logout, Argon2id hashes, cookie/Bearer auth, validation, rate limiting, profile/password changes, token invalidation.
- `test_converter_api.py` — compatibility registry/API, upload validation (extension/MIME/signature/size), ownership isolation, job lifecycle and cleanup.
- `test_converters_real.py` — real office/PDF/spreadsheet/image/OCR conversions, including DOCX → TXT paragraph/table extraction, XLSX → PDF, image OCR → TXT/DOCX/PPTX and image → XLSX real cells, PDF table extraction, PDF → JPG/PNG/WEBP, multi-page PDF → image rejection, and honest failures for blank/no-table inputs, plus checks that temporary conversion workdirs and LibreOffice profiles are removed.
- `test_office_runtime.py` — LibreOffice process-tree termination on timeout and cleanup of read-only profile trees.
- `test_grammar.py` — live Ollama grammar correction, protection of numbers/formulas in spreadsheets, and clean rejection when LLM is disabled.
- `test_checklists.py` — checklist/task CRUD, toggling, progress, filters, ownership isolation.
- `test_storage.py` — vault setup/unlock/lock/auto-lock, AES-256-GCM blob encryption, tamper detection, folders, search/sort/rename/move, recursive delete, authenticated download, cross-user isolation.
- `test_dashboard_security.py` — empty and populated dashboard data, security headers, rate limits, sanitized 500 errors.

Tests require PostgreSQL on `127.0.0.1:55432`, LibreOffice, and (for the live grammar test) Ollama with `llama3.2:3b` running at `LLM_BASE_URL`. The suite takes roughly 8–10 minutes because it invokes real LibreOffice/OCR/LLM work (a warm LibreOffice profile cache is reused across runs).

Frontend verification:

- `cd frontend; npm run build` (TypeScript strict build + Vite production bundle) passes.
- A live browser smoke test was run against the FastAPI-served build: register, empty dashboard, CSV → XLSX conversion and download, checklist/task creation and completion, vault setup/upload/lock/wrong-password/unlock, and profile update.

---

## Honest limitations & operational notes

1. **PaddleOCR is not installed on this machine.** Its native installation failed in this environment (access denied while replacing `cv2.pyd` during the attempted install). RapidOCR (`rapidocr-onnxruntime`) is installed, licensed, and tested as the active OCR engine. To use PaddleOCR, install `paddlepaddle` and `paddleocr` into the backend venv; the adapter will prefer it automatically under `OCR_ENGINE=auto`.
2. **PDF → XLSX only exports ruled tables detected by PyMuPDF.** If no tables are detected, the job fails with an explanation rather than producing an empty or fabricated workbook. Other text on the PDF page is not exported.
3. **PDF → image supports single-page PDFs only**; multi-page PDFs are rejected with a clear message.
4. **PDF → DOCX** reconstructs text approximately and does not reproduce complex multi-column layout, vector drawings, annotations, or scanned image layers. Scanned PDFs are not OCR'd on PDF routes — export page images and use image OCR routes instead.
5. **Office fidelity depends on LibreOffice.** Complex layouts, fonts, animations, macros, charts, and tracked changes may differ from Microsoft Office. Spreadsheet → CSV exports only the active worksheet; formula cells without cached values fall back to formula text with a warning.
6. **TIFF**: only the first frame of a multi-page TIFF is converted.
7. **AI grammar correction requires a reachable OpenAI-compatible LLM.** The default is local Ollama; if it is stopped or the model is missing, the feature reports that honestly and grammar-enabled conversion requests fail rather than returning uncorrected output as successful.
8. **Vault key cache and rate limiter are in-process.** Run a single Uvicorn worker. Restarting the server locks every vault (users unlock again with their vault password); rate-limit counters reset on restart. If scaling to multiple workers, move the key cache to a shared secret store (e.g. Redis with encryption) and the rate limiter to a shared backend first.
9. **Vault passwords cannot be recovered.** No copy of the derived key is stored. Losing the vault password means losing access to the encrypted files.
10. **Local PostgreSQL uses trust authentication on `127.0.0.1:55432`**, which is acceptable only for this local development setup. Use the Docker Compose service or a managed PostgreSQL with real credentials for anything exposed beyond localhost.
11. **Optional ClamAV scanning is disabled by default** and was not exercised against a live ClamAV daemon. If enabled without a reachable daemon, uploads are rejected fail-closed.
12. **No frontend unit-test runner is configured**; frontend correctness is currently covered by the strict TypeScript build and the live browser/API smoke checks described above.
13. The app has no password-reset/email-verification flow; accounts are created and recovered manually in this local workspace.
#   S m a r t R e p o r t - A I  
 