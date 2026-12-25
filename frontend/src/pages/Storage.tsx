import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  Clock3,
  Download,
  Folder as FolderIcon,
  FolderOpen,
  FolderPlus,
  HardDrive,
  Home,
  Info,
  KeyRound,
  Lock,
  LockOpen,
  MoveRight,
  Pencil,
  RefreshCw,
  Search,
  ShieldCheck,
  ShieldAlert,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { FormatIcon } from "../components/FormatIcon";
import {
  Alert,
  ConfirmDialog,
  EmptyState,
  Modal,
  PageHeader,
  PasswordField,
  Spinner,
} from "../components/ui";
import { useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";
import { api, ApiError, errorMessage } from "../lib/api";
import { formatBytes, formatDate, formatShortDate, pluralize } from "../lib/format";
import type { FileList, Folder, FolderList, StoredFile, VaultStatus } from "../lib/types";

const AUTO_LOCK_OPTIONS = [5, 10, 15, 30, 60];

const SORT_OPTIONS = [
  { value: "date", label: "Date uploaded" },
  { value: "name", label: "Name" },
  { value: "size", label: "Size" },
] as const;

type SortValue = (typeof SORT_OPTIONS)[number]["value"];

function isVaultBlocked(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 409 || error.status === 423);
}

// --------------------------------------------------------------------------- setup / lock screens

function VaultSetupScreen({
  onDone,
}: {
  onDone: (status: VaultStatus) => void;
}) {
  const toast = useToast();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [minutes, setMinutes] = useState("15");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const strongEnough = password.length >= 8 && /[A-Za-z]/.test(password) && /\d/.test(password);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setError(null);
    if (!strongEnough) {
      setError("Vault password must be at least 8 characters and contain a letter and a number.");
      return;
    }
    if (password !== confirm) {
      setError("Vault password and confirmation do not match.");
      return;
    }
    const parsed = Number(minutes);
    if (!Number.isInteger(parsed) || parsed < 1 || parsed > 120) {
      setError("Auto-lock must be a whole number between 1 and 120 minutes.");
      return;
    }
    setBusy(true);
    try {
      const status = await api.post<VaultStatus>("/api/vault/setup", {
        password,
        confirm_password: confirm,
        auto_lock_minutes: parsed,
      });
      toast.success("Your encrypted vault is ready.");
      onDone(status);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="mx-auto max-w-2xl animate-fade-up">
      <div className="card overflow-hidden">
        <div className="relative overflow-hidden bg-linear-to-br from-brand-700 via-brand-600 to-brand-900 px-6 py-7 text-white">
          <div className="pointer-events-none absolute -top-16 -right-10 h-48 w-48 rounded-full bg-accent-400/30 blur-3xl" />
          <span className="relative mb-4 inline-flex h-12 w-12 items-center justify-center rounded-2xl bg-white/12 ring-1 ring-white/25">
            <Lock className="h-6 w-6" />
          </span>
          <h2 className="relative text-xl font-extrabold tracking-tight">Set up your encrypted vault</h2>
          <p className="relative mt-2 max-w-lg text-sm leading-relaxed text-brand-100">
            Secure Storage keeps your private files encrypted at rest with <strong className="text-white">AES-256-GCM</strong>.
            The encryption key is derived from your vault password with <strong className="text-white">Argon2id</strong>{" "}
            and lives only in server memory while the vault is unlocked. It is never stored in the database or on disk.
          </p>
        </div>

        <form onSubmit={submit} className="space-y-4 p-6" noValidate>
          {error && <Alert kind="error">{error}</Alert>}
          <PasswordField
            label="Create a vault password"
            value={password}
            onChange={setPassword}
            autoComplete="new-password"
            placeholder="At least 8 characters, with a letter and a number"
            hint="Use a password you will remember — it cannot be recovered or reset if lost."
          />
          <PasswordField
            label="Confirm vault password"
            value={confirm}
            onChange={setConfirm}
            autoComplete="new-password"
            placeholder="Repeat your vault password"
          />
          {confirm.length > 0 && confirm !== password && (
            <p className="-mt-1 text-xs font-medium text-rose-600">Passwords do not match yet.</p>
          )}
          <div>
            <label htmlFor="setup-auto-lock" className="label">
              Auto-lock after inactivity
            </label>
            <select
              id="setup-auto-lock"
              className="input"
              value={AUTO_LOCK_OPTIONS.includes(Number(minutes)) ? minutes : "custom"}
              onChange={(event) => {
                if (event.target.value === "custom") setMinutes("1");
                else setMinutes(event.target.value);
              }}
            >
              {AUTO_LOCK_OPTIONS.map((option) => (
                <option key={option} value={String(option)}>
                  {option} minutes
                </option>
              ))}
              {!AUTO_LOCK_OPTIONS.includes(Number(minutes)) && <option value="custom">Custom…</option>}
            </select>
          </div>
          {!AUTO_LOCK_OPTIONS.includes(Number(minutes)) && (
            <div>
              <label htmlFor="setup-custom-minutes" className="label">
                Custom auto-lock (minutes)
              </label>
              <input
                id="setup-custom-minutes"
                type="number"
                min={1}
                max={120}
                className="input"
                value={minutes}
                onChange={(event) => setMinutes(event.target.value)}
              />
            </div>
          )}
          <ul className="space-y-1.5 rounded-2xl border border-slate-200 bg-slate-50/70 p-4 text-xs leading-relaxed text-slate-600">
            <li className="font-semibold text-slate-700">How your vault protects files</li>
            <li>· Every file is encrypted with its own random nonce before being written to private storage.</li>
            <li>· Ciphertext is bound to your account and file ID, so tampering or swapping blobs is detected.</li>
            <li>· The vault locks on demand or automatically after inactivity; your key is discarded from memory.</li>
          </ul>
          <button type="submit" className="btn btn-primary w-full" disabled={busy}>
            {busy ? <Spinner className="h-4 w-4" /> : <ShieldCheck className="h-4 w-4" />}
            {busy ? "Creating encrypted vault…" : "Create vault"}
          </button>
        </form>
      </div>
    </section>
  );
}

function VaultLockedScreen({
  vault,
  onUnlocked,
  onRefresh,
}: {
  vault: VaultStatus;
  onUnlocked: (status: VaultStatus) => void;
  onRefresh: () => void;
}) {
  const toast = useToast();
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    if (!password) {
      setError("Enter your vault password.");
      return;
    }
    setError(null);
    setBusy(true);
    try {
      const status = await api.post<VaultStatus>("/api/vault/unlock", { password });
      setPassword("");
      toast.success("Vault unlocked.");
      onUnlocked(status);
    } catch (err) {
      setError(errorMessage(err));
      setPassword("");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="mx-auto max-w-xl animate-fade-up">
      <div className="card p-7 text-center">
        <span className="mx-auto mb-4 flex h-16 w-16 items-center justify-center rounded-2xl bg-accent-50 text-accent-600 ring-1 ring-accent-100">
          <Lock className="h-8 w-8" />
        </span>
        <h2 className="text-xl font-extrabold tracking-tight text-ink">Your vault is locked</h2>
        <p className="mx-auto mt-2 max-w-md text-sm leading-relaxed text-slate-600">
          Your files stay encrypted with AES-256-GCM while the vault is locked. Enter your vault password to derive
          the key in memory and unlock Secure Storage.
        </p>
        <div className="mx-auto mt-5 flex max-w-sm flex-wrap items-center justify-center gap-2 text-xs">
          <span className="badge badge-purple">
            <ShieldCheck className="h-3 w-3" />
            {vault.encryption_algorithm ?? "AES-256-GCM"}
          </span>
          <span className="badge badge-blue">KDF: {vault.kdf ?? "Argon2id"}</span>
          {vault.auto_lock_minutes && (
            <span className="badge badge-slate">Auto-lock {vault.auto_lock_minutes} min</span>
          )}
        </div>
        <form onSubmit={submit} className="mt-7 space-y-4 text-left" noValidate>
          {error && <Alert kind="error">{error}</Alert>}
          <PasswordField
            label="Vault password"
            value={password}
            onChange={setPassword}
            autoComplete="off"
            placeholder="Enter your vault password"
          />
          <button type="submit" className="btn btn-primary w-full" disabled={busy}>
            {busy ? <Spinner className="h-4 w-4" /> : <KeyRound className="h-4 w-4" />}
            {busy ? "Deriving key & unlocking…" : "Unlock vault"}
          </button>
        </form>
        <button
          type="button"
          onClick={onRefresh}
          className="mt-4 inline-flex items-center gap-1.5 text-xs font-semibold text-slate-500 hover:text-brand-700"
        >
          <RefreshCw className="h-3.5 w-3.5" />
          Refresh vault status
        </button>
      </div>
    </section>
  );
}

// --------------------------------------------------------------------------- main page

export function StoragePage() {
  const toast = useToast();
  const { refresh: refreshUser } = useAuth();

  const [vault, setVault] = useState<VaultStatus | null>(null);
  const [vaultError, setVaultError] = useState<string | null>(null);
  const [vaultLoading, setVaultLoading] = useState(true);

  const [listing, setListing] = useState<FileList | null>(null);
  const [listingError, setListingError] = useState<string | null>(null);
  const [listingLoading, setListingLoading] = useState(false);

  const [folderId, setFolderId] = useState<number | null>(null);
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<SortValue>("date");
  const [order, setOrder] = useState<"asc" | "desc">("desc");

  const [now, setNow] = useState(() => Date.now());
  const [locking, setLocking] = useState(false);
  const [autoLockBusy, setAutoLockBusy] = useState(false);

  const [uploading, setUploading] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // modals
  const [newFolderOpen, setNewFolderOpen] = useState(false);
  const [newFolderName, setNewFolderName] = useState("");
  const [newFolderError, setNewFolderError] = useState<string | null>(null);
  const [newFolderBusy, setNewFolderBusy] = useState(false);

  const [renameFolder, setRenameFolder] = useState<Folder | null>(null);
  const [renameFolderName, setRenameFolderName] = useState("");
  const [renameFolderError, setRenameFolderError] = useState<string | null>(null);
  const [renameFolderBusy, setRenameFolderBusy] = useState(false);

  const [deleteFolder, setDeleteFolder] = useState<Folder | null>(null);
  const [deleteFolderBusy, setDeleteFolderBusy] = useState(false);

  const [moveFile, setMoveFile] = useState<StoredFile | null>(null);
  const [moveName, setMoveName] = useState("");
  const [moveTarget, setMoveTarget] = useState<string>("root");
  const [allFolders, setAllFolders] = useState<Folder[]>([]);
  const [moveError, setMoveError] = useState<string | null>(null);
  const [moveBusy, setMoveBusy] = useState(false);
  const [foldersLoading, setFoldersLoading] = useState(false);

  const [deleteFile, setDeleteFile] = useState<StoredFile | null>(null);
  const [deleteFileBusy, setDeleteFileBusy] = useState(false);
  const [downloadingId, setDownloadingId] = useState<number | null>(null);

  const unlocked = Boolean(vault?.configured && vault.unlocked);

  // --- vault status loading
  const loadVault = useCallback(async () => {
    setVaultError(null);
    try {
      const status = await api.get<VaultStatus>("/api/vault/status");
      setVault(status);
    } catch (err) {
      setVaultError(errorMessage(err));
    } finally {
      setVaultLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadVault();
  }, [loadVault]);

  // --- countdown ticker
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  // --- periodically re-check vault status so auto-lock is reflected
  useEffect(() => {
    if (!unlocked) return;
    const timer = window.setInterval(() => {
      api
        .get<VaultStatus>("/api/vault/status")
        .then((status) => {
          setVault((current) => {
            if (current?.unlocked && !status.unlocked) {
              toast.info("Vault auto-locked after inactivity.");
            }
            return status;
          });
        })
        .catch(() => undefined);
    }, 12000);
    return () => window.clearInterval(timer);
  }, [unlocked, toast]);

  const handleVaultBlocked = useCallback(
    (err: unknown): boolean => {
      if (!isVaultBlocked(err)) return false;
      setListing(null);
      void loadVault();
      return true;
    },
    [loadVault],
  );

  // --- debounce search
  useEffect(() => {
    const timer = window.setTimeout(() => setSearch(searchInput.trim()), 350);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  // --- load listing
  const loadListing = useCallback(
    async (opts?: { silent?: boolean }) => {
      if (!unlocked) return;
      setListingError(null);
      if (!opts?.silent) setListingLoading(true);
      try {
        const params = new URLSearchParams({ sort, order });
        if (folderId !== null) params.set("folder_id", String(folderId));
        if (search) params.set("search", search);
        const result = await api.get<FileList>(`/api/files?${params.toString()}`);
        setListing(result);
        if (result.vault) setVault(result.vault);
      } catch (err) {
        if (!handleVaultBlocked(err)) setListingError(errorMessage(err));
      } finally {
        if (!opts?.silent) setListingLoading(false);
      }
    },
    [unlocked, folderId, search, sort, order, handleVaultBlocked],
  );

  useEffect(() => {
    if (unlocked) void loadListing();
  }, [unlocked, loadListing]);

  // Reset folder if listing says it's not found? handleVaultBlocked handles locks.

  const crumbs = listing?.breadcrumbs ?? [{ id: null, folder_name: "All Files" }];
  const folders = listing?.folders ?? [];
  const files = listing?.files ?? [];

  const effectiveRemaining = useMemo(() => {
    if (!vault?.expires_at) return null;
    const ms = new Date(vault.expires_at).getTime() - now;
    if (Number.isNaN(ms) || ms <= 0) return null;
    const total = Math.floor(ms / 1000);
    return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
  }, [vault?.expires_at, now]);

  // --- actions
  async function handleSetupDone(status: VaultStatus) {
    setVault(status);
    setFolderId(null);
    setSearchInput("");
    setSearch("");
    await refreshUser();
  }

  async function handleUnlocked(status: VaultStatus) {
    setVault(status);
    if (!vault?.configured) await refreshUser();
  }

  async function handleLock() {
    if (locking) return;
    setLocking(true);
    try {
      const status = await api.post<VaultStatus>("/api/vault/lock");
      setVault(status);
      setListing(null);
      resetModals();
      toast.success("Vault locked. Your encryption key was removed from memory.");
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setLocking(false);
    }
  }

  function resetModals() {
    setNewFolderOpen(false);
    setRenameFolder(null);
    setDeleteFolder(null);
    setMoveFile(null);
    setDeleteFile(null);
  }

  async function handleAutoLock(minutes: number) {
    if (autoLockBusy) return;
    setAutoLockBusy(true);
    try {
      const status = await api.put<VaultStatus>("/api/vault/settings", { auto_lock_minutes: minutes });
      setVault(status);
      toast.success(`Auto-lock set to ${minutes} minutes of inactivity.`);
    } catch (err) {
      if (!handleVaultBlocked(err)) toast.error(errorMessage(err));
    } finally {
      setAutoLockBusy(false);
    }
  }

  async function handleUpload(file: File | null | undefined) {
    if (!file || uploading) return;
    setUploading(true);
    try {
      const formData = new FormData();
      formData.append("file", file, file.name);
      if (folderId !== null && !search) formData.append("folder_id", String(folderId));
      const stored = await api.upload<StoredFile>("/api/files", formData);
      toast.success(`"${stored.original_filename}" encrypted and stored.`);
      await loadListing();
    } catch (err) {
      if (!handleVaultBlocked(err)) toast.error(errorMessage(err));
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  async function handleCreateFolder(event: FormEvent) {
    event.preventDefault();
    if (newFolderBusy) return;
    const name = newFolderName.trim();
    if (!name) {
      setNewFolderError("Enter a folder name.");
      return;
    }
    setNewFolderBusy(true);
    setNewFolderError(null);
    try {
      await api.post<Folder>("/api/folders", {
        folder_name: name,
        parent_folder_id: search ? null : folderId,
      });
      toast.success(`Folder "${name}" created.`);
      setNewFolderOpen(false);
      setSearchInput("");
      setSearch("");
      await loadListing();
    } catch (err) {
      if (!handleVaultBlocked(err)) setNewFolderError(errorMessage(err));
      else setNewFolderOpen(false);
    } finally {
      setNewFolderBusy(false);
    }
  }

  async function handleRenameFolder(event: FormEvent) {
    event.preventDefault();
    if (!renameFolder || renameFolderBusy) return;
    const name = renameFolderName.trim();
    if (!name) {
      setRenameFolderError("Folder name cannot be empty.");
      return;
    }
    setRenameFolderBusy(true);
    setRenameFolderError(null);
    try {
      await api.put<Folder>(`/api/folders/${renameFolder.id}`, { folder_name: name });
      toast.success("Folder renamed.");
      setRenameFolder(null);
      await loadListing();
    } catch (err) {
      if (!handleVaultBlocked(err)) setRenameFolderError(errorMessage(err));
      else setRenameFolder(null);
    } finally {
      setRenameFolderBusy(false);
    }
  }

  async function handleDeleteFolder() {
    if (!deleteFolder) return;
    setDeleteFolderBusy(true);
    try {
      const result = await api.delete<{ detail: string; deleted_files: number }>(`/api/folders/${deleteFolder.id}`);
      toast.success(
        `Folder deleted${result.deleted_files ? ` along with ${pluralize(result.deleted_files, "encrypted file")}` : ""}.`,
      );
      setDeleteFolder(null);
      await loadListing();
    } catch (err) {
      if (!handleVaultBlocked(err)) toast.error(errorMessage(err));
      setDeleteFolder(null);
    } finally {
      setDeleteFolderBusy(false);
    }
  }

  async function openMove(file: StoredFile) {
    setMoveFile(file);
    setMoveName(file.original_filename);
    setMoveTarget(file.folder_id === null ? "root" : String(file.folder_id));
    setMoveError(null);
    setFoldersLoading(true);
    setAllFolders([]);
    try {
      const result = await api.get<FolderList>("/api/folders");
      setAllFolders(result.folders);
    } catch (err) {
      if (!handleVaultBlocked(err)) setMoveError(errorMessage(err));
    } finally {
      setFoldersLoading(false);
    }
  }

  async function handleMove(event: FormEvent) {
    event.preventDefault();
    if (!moveFile || moveBusy) return;
    const name = moveName.trim();
    if (!name) {
      setMoveError("Filename cannot be empty.");
      return;
    }
    const targetId = moveTarget === "root" ? null : Number(moveTarget);
    const payload: Record<string, unknown> = {};
    if (name !== moveFile.original_filename) payload.original_filename = name;
    if (targetId !== moveFile.folder_id) payload.folder_id = targetId;
    if (Object.keys(payload).length === 0) {
      setMoveFile(null);
      return;
    }
    setMoveBusy(true);
    setMoveError(null);
    try {
      const updated = await api.put<StoredFile>(`/api/files/${moveFile.id}`, payload);
      toast.success(`"${updated.original_filename}" updated.`);
      setMoveFile(null);
      await loadListing();
    } catch (err) {
      if (!handleVaultBlocked(err)) {
        setMoveError(errorMessage(err));
      } else {
        setMoveFile(null);
      }
    } finally {
      setMoveBusy(false);
    }
  }

  async function handleDeleteFile() {
    if (!deleteFile) return;
    setDeleteFileBusy(true);
    try {
      await api.delete(`/api/files/${deleteFile.id}`);
      toast.success(`"${deleteFile.original_filename}" permanently deleted.`);
      setDeleteFile(null);
      await loadListing();
    } catch (err) {
      if (!handleVaultBlocked(err)) toast.error(errorMessage(err));
      setDeleteFile(null);
    } finally {
      setDeleteFileBusy(false);
    }
  }

  async function handleDownload(file: StoredFile) {
    setDownloadingId(file.id);
    try {
      await api.download(file.download_url, file.original_filename);
    } catch (err) {
      if (!handleVaultBlocked(err)) toast.error(errorMessage(err));
    } finally {
      setDownloadingId(null);
    }
  }

  function toggleOrder() {
    setOrder((current) => (current === "asc" ? "desc" : "asc"));
  }

  // --- render
  return (
    <div className="animate-fade-up">
      <PageHeader
        eyebrow="Secure Storage"
        title="Encrypted vault"
        description="Store private files inside your personal AES-256-GCM encrypted vault, organised in folders and protected by a password only you know."
      />

      {vaultError && (
        <div className="mb-5">
          <Alert kind="error">
            Could not check vault status: {vaultError}{" "}
            <button type="button" className="font-semibold underline" onClick={() => void loadVault()}>
              Retry
            </button>
          </Alert>
        </div>
      )}

      {vaultLoading && !vault && (
        <div className="flex items-center justify-center gap-2 py-20 text-sm text-slate-500">
          <Spinner className="h-5 w-5 text-brand-600" />
          Checking your vault…
        </div>
      )}

      {vault && !vault.configured && <VaultSetupScreen onDone={(status) => void handleSetupDone(status)} />}

      {vault && vault.configured && !vault.unlocked && (
        <VaultLockedScreen vault={vault} onUnlocked={(status) => void handleUnlocked(status)} onRefresh={() => void loadVault()} />
      )}

      {vault && vault.configured && vault.unlocked && (
        <>
          {/* Vault control bar */}
          <section className="card mb-5 flex flex-col gap-4 p-4 sm:p-5" aria-label="Vault controls">
            <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
              <div className="flex items-start gap-3">
                <span
                  className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl ring-1 ring-inset ${
                    effectiveRemaining
                      ? "bg-mint-50 text-mint-700 ring-mint-100"
                      : "bg-accent-50 text-accent-700 ring-accent-100"
                  }`}
                >
                  {effectiveRemaining ? <LockOpen className="h-5 w-5" /> : <ShieldAlert className="h-5 w-5" />}
                </span>
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="text-sm font-bold text-ink">Vault unlocked</p>
                    <span className="badge badge-purple">
                      <ShieldCheck className="h-3 w-3" />
                      {vault.encryption_algorithm ?? "AES-256-GCM"}
                    </span>
                    <span className="badge badge-blue">KDF {vault.kdf ?? "Argon2id"}</span>
                  </div>
                  <p className="mt-1 flex items-center gap-1.5 text-xs text-slate-500">
                    <Clock3 className="h-3.5 w-3.5" />
                    {effectiveRemaining
                      ? `Auto-locks after ${vault.auto_lock_minutes} min of inactivity — about ${effectiveRemaining} remaining.`
                      : "Auto-lock window is about to expire — your next action will refresh it."}
                  </p>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <label htmlFor="auto-lock-select" className="text-xs font-semibold text-slate-600">
                  Auto-lock
                </label>
                <select
                  id="auto-lock-select"
                  className="input w-auto py-2 text-xs"
                  value={vault.auto_lock_minutes ?? 15}
                  disabled={autoLockBusy}
                  onChange={(event) => void handleAutoLock(Number(event.target.value))}
                >
                  {[1, 5, 10, 15, 30, 60, 120].map((minutes) => (
                    <option key={minutes} value={minutes}>
                      {minutes} min
                    </option>
                  ))}
                </select>
                <button type="button" className="btn btn-secondary btn-sm" onClick={() => void loadListing()} disabled={listingLoading}>
                  {listingLoading ? <Spinner className="h-3.5 w-3.5" /> : <RefreshCw className="h-3.5 w-3.5" />}
                  Refresh
                </button>
                <button type="button" className="btn btn-danger btn-sm" onClick={() => void handleLock()} disabled={locking}>
                  {locking ? <Spinner className="h-3.5 w-3.5" /> : <Lock className="h-3.5 w-3.5" />}
                  Lock vault
                </button>
              </div>
            </div>
            <div className="flex items-start gap-2 rounded-xl bg-slate-50 px-3.5 py-2.5 text-xs leading-relaxed text-slate-500">
              <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-400" />
              Files are validated by real signature, encrypted with AES-256-GCM and stored as unreadable blobs. Downloads
              decrypt in memory only for your authenticated session. Deleting a folder removes everything inside it.
            </div>
          </section>

          {/* Toolbar */}
          <section className="card mb-4 flex flex-col gap-3 p-4 xl:flex-row xl:items-center xl:justify-between" aria-label="File browser controls">
            <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5 text-sm">
              {crumbs.map((crumb, index) => {
                const isLast = index === crumbs.length - 1;
                return (
                  <span key={`${crumb.id ?? "root"}-${index}`} className="inline-flex items-center gap-1.5">
                    {index > 0 && <span className="text-slate-300">/</span>}
                    <button
                      type="button"
                      disabled={isLast}
                      onClick={() => {
                        setSearchInput("");
                        setSearch("");
                        setFolderId(crumb.id);
                      }}
                      className={`inline-flex max-w-[12rem] cursor-pointer items-center gap-1.5 truncate rounded-lg px-2 py-1 text-sm font-bold transition ${
                        isLast
                          ? "cursor-default bg-brand-50 text-brand-800"
                          : "text-slate-500 hover:bg-slate-100 hover:text-brand-700"
                      }`}
                      title={crumb.folder_name}
                    >
                      {index === 0 ? <Home className="h-3.5 w-3.5 shrink-0" /> : <FolderIcon className="h-3.5 w-3.5 shrink-0" />}
                      <span className="truncate">{crumb.folder_name}</span>
                    </button>
                  </span>
                );
              })}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div className="relative min-w-[11rem] flex-1">
                <Search className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-slate-400" />
                <input
                  type="search"
                  className="input py-2 pr-8 pl-9 text-sm"
                  placeholder="Search all files…"
                  value={searchInput}
                  onChange={(event) => setSearchInput(event.target.value)}
                  aria-label="Search all files"
                />
                {searchInput && (
                  <button
                    type="button"
                    onClick={() => setSearchInput("")}
                    className="absolute top-1/2 right-2 -translate-y-1/2 cursor-pointer rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                    aria-label="Clear search"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
              <div className="flex items-center gap-1.5">
                <label htmlFor="sort-select" className="sr-only">
                  Sort files by
                </label>
                <select
                  id="sort-select"
                  className="input w-auto py-2 text-sm"
                  value={sort}
                  onChange={(event) => setSort(event.target.value as SortValue)}
                >
                  {SORT_OPTIONS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className="btn-icon border border-slate-200 bg-white"
                  onClick={toggleOrder}
                  aria-label={`Sort ${order === "asc" ? "descending" : "ascending"}`}
                  title={order === "asc" ? "Ascending" : "Descending"}
                >
                  {order === "asc" ? <ArrowUp className="h-4 w-4" /> : <ArrowDown className="h-4 w-4" />}
                </button>
              </div>
              <button
                type="button"
                className="btn btn-secondary py-2"
                onClick={() => {
                  setNewFolderName("");
                  setNewFolderError(null);
                  setNewFolderOpen(true);
                }}
              >
                <FolderPlus className="h-4 w-4" />
                New folder
              </button>
              <button
                type="button"
                className="btn btn-primary py-2"
                onClick={() => fileInputRef.current?.click()}
                disabled={uploading}
              >
                {uploading ? <Spinner className="h-4 w-4" /> : <Upload className="h-4 w-4" />}
                {uploading ? "Encrypting & uploading…" : "Upload file"}
              </button>
              <input
                ref={fileInputRef}
                type="file"
                className="sr-only"
                onChange={(event) => void handleUpload(event.target.files?.[0])}
                tabIndex={-1}
                aria-label="Choose a file to encrypt and store"
              />
            </div>
          </section>

          {search && (
            <div className="mb-4 flex items-center justify-between gap-3 rounded-2xl border border-sky-200 bg-sky-50/80 px-4 py-2.5 text-xs text-sky-800">
              <span className="inline-flex items-center gap-2">
                <Search className="h-3.5 w-3.5" />
                Searching all folders for <strong>“{search}”</strong> — {listing ? pluralize(listing.total_files, "match", "matches") : "…"}
              </span>
              <button type="button" className="font-bold underline" onClick={() => setSearchInput("")}>
                Clear
              </button>
            </div>
          )}

          {listingError && (
            <div className="mb-4">
              <Alert kind="error">
                {listingError}{" "}
                <button type="button" className="font-semibold underline" onClick={() => void loadListing()}>
                  Try again
                </button>
              </Alert>
            </div>
          )}

          {/* File list */}
          <section className="card overflow-hidden" aria-label="Encrypted files and folders">
            {listingLoading && !listing ? (
              <div className="flex items-center justify-center gap-2 py-16 text-sm text-slate-500">
                <Spinner className="h-5 w-5 text-brand-600" />
                Decrypting your file list…
              </div>
            ) : folders.length === 0 && files.length === 0 ? (
              <EmptyState
                icon={<ShieldCheck className="h-6 w-6" />}
                title={search ? "No files match your search" : "This folder is empty"}
                description={
                  search
                    ? `No stored files match “${search}”. Try a different name.`
                    : "Upload a file or create a folder. Everything you store here is encrypted with AES-256-GCM before it touches disk."
                }
                action={
                  !search ? (
                    <button type="button" className="btn btn-primary" onClick={() => fileInputRef.current?.click()}>
                      <Upload className="h-4 w-4" />
                      Upload your first file
                    </button>
                  ) : undefined
                }
                className="py-16"
              />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[42rem] text-left text-sm">
                  <thead>
                    <tr className="border-b border-slate-100 bg-slate-50/70 text-[11px] font-bold tracking-wider text-slate-500 uppercase">
                      <th className="px-5 py-3">Name</th>
                      <th className="px-4 py-3">Format</th>
                      <th className="px-4 py-3">Size</th>
                      <th className="px-4 py-3">Added</th>
                      <th className="px-5 py-3 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {folders.map((folder) => (
                      <tr key={`folder-${folder.id}`} className="transition hover:bg-brand-50/30">
                        <td className="px-5 py-3.5">
                          <button
                            type="button"
                            onClick={() => {
                              setSearchInput("");
                              setSearch("");
                              setFolderId(folder.id);
                            }}
                            className="group inline-flex max-w-full cursor-pointer items-center gap-3 text-left"
                          >
                            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-accent-50 text-accent-600 ring-1 ring-accent-100 ring-inset">
                              <FolderIcon className="h-5 w-5" />
                            </span>
                            <span className="min-w-0">
                              <span className="block truncate text-sm font-bold text-ink group-hover:text-brand-700">{folder.folder_name}</span>
                              <span className="block text-xs text-slate-400">Folder</span>
                            </span>
                          </button>
                        </td>
                        <td className="px-4 py-3.5">
                          <span className="badge badge-orange">Folder</span>
                        </td>
                        <td className="px-4 py-3.5 text-slate-400">—</td>
                        <td className="px-4 py-3.5 text-xs text-slate-500">{formatShortDate(folder.created_at)}</td>
                        <td className="px-5 py-3.5">
                          <div className="flex items-center justify-end gap-1">
                            <button
                              type="button"
                              className="btn-icon h-8 w-8"
                              title="Open folder"
                              aria-label={`Open folder ${folder.folder_name}`}
                              onClick={() => {
                                setSearchInput("");
                                setSearch("");
                                setFolderId(folder.id);
                              }}
                            >
                              <FolderOpen className="h-4 w-4" />
                            </button>
                            <button
                              type="button"
                              className="btn-icon h-8 w-8"
                              title="Rename folder"
                              aria-label={`Rename folder ${folder.folder_name}`}
                              onClick={() => {
                                setRenameFolder(folder);
                                setRenameFolderName(folder.folder_name);
                                setRenameFolderError(null);
                              }}
                            >
                              <Pencil className="h-4 w-4" />
                            </button>
                            <button
                              type="button"
                              className="btn-icon h-8 w-8 hover:bg-rose-50 hover:text-rose-600"
                              title="Delete folder"
                              aria-label={`Delete folder ${folder.folder_name}`}
                              onClick={() => setDeleteFolder(folder)}
                            >
                              <Trash2 className="h-4 w-4" />
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))}
                    {files.map((file) => (
                      <tr key={`file-${file.id}`} className="transition hover:bg-slate-50/70">
                        <td className="px-5 py-3.5">
                          <div className="flex items-center gap-3">
                            <FormatIcon format={file.file_format} size="md" />
                            <div className="min-w-0">
                              <p className="max-w-[16rem] truncate text-sm font-bold text-ink" title={file.original_filename}>
                                {file.original_filename}
                              </p>
                              <p className="inline-flex items-center gap-1 text-[11px] text-slate-400">
                                <Lock className="h-3 w-3" />
                                Encrypted
                              </p>
                            </div>
                          </div>
                        </td>
                        <td className="px-4 py-3.5">
                          <span className="badge badge-slate">{file.file_format.toUpperCase()}</span>
                        </td>
                        <td className="px-4 py-3.5 text-xs font-semibold text-slate-600">{formatBytes(file.file_size)}</td>
                        <td className="px-4 py-3.5 text-xs text-slate-500" title={formatDate(file.created_at)}>
                          {formatShortDate(file.created_at)}
                        </td>
                        <td className="px-5 py-3.5">
                          <div className="flex items-center justify-end gap-1">
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              onClick={() => void handleDownload(file)}
                              disabled={downloadingId === file.id}
                            >
                              {downloadingId === file.id ? <Spinner className="h-3.5 w-3.5" /> : <Download className="h-3.5 w-3.5" />}
                              Download
                            </button>
                            <button
                              type="button"
                              className="btn-icon h-8 w-8"
                              title="Rename or move file"
                              aria-label={`Rename or move ${file.original_filename}`}
                              onClick={() => void openMove(file)}
                            >
                              <MoveRight className="h-4 w-4" />
                            </button>
                            <button
                              type="button"
                              className="btn-icon h-8 w-8 hover:bg-rose-50 hover:text-rose-600"
                              title="Delete file"
                              aria-label={`Delete ${file.original_filename}`}
                              onClick={() => setDeleteFile(file)}
                            >
                              <Trash2 className="h-4 w-4" />
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {listing && (files.length > 0 || folders.length > 0) && (
              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 bg-slate-50/50 px-5 py-3 text-xs text-slate-500">
                <span className="inline-flex items-center gap-1.5">
                  <HardDrive className="h-3.5 w-3.5" />
                  {pluralize(folders.length, "folder")} · {pluralize(files.length, "file")} · {formatBytes(listing.total_size)} encrypted
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <ArrowUpDown className="h-3.5 w-3.5" />
                  Sorted by {SORT_OPTIONS.find((option) => option.value === sort)?.label.toLowerCase()} ({order === "asc" ? "ascending" : "descending"})
                </span>
              </div>
            )}
          </section>

          <div className="mt-4 flex items-start gap-2 px-1 text-xs leading-relaxed text-slate-500">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" />
            <p>
              Lost vault passwords cannot be recovered — the key only exists while unlocked in server memory and no copy
              is stored. Locks apply per account: locking your vault never affects other users.
            </p>
          </div>

          {/* New folder modal */}
          <Modal
            open={newFolderOpen}
            onClose={() => (newFolderBusy ? undefined : setNewFolderOpen(false))}
            title="New folder"
            description={
              search
                ? "Search is active, so the folder will be created in “All Files”."
                : `Create a folder inside “${crumbs[crumbs.length - 1]?.folder_name ?? "All Files"}”.`
            }
            maxWidth="max-w-md"
          >
            <form onSubmit={handleCreateFolder} className="space-y-4" noValidate>
              {newFolderError && <Alert kind="error">{newFolderError}</Alert>}
              <div>
                <label htmlFor="new-folder-name" className="label">
                  Folder name
                </label>
                <input
                  id="new-folder-name"
                  className="input"
                  value={newFolderName}
                  onChange={(event) => setNewFolderName(event.target.value)}
                  placeholder="e.g. Contracts"
                  maxLength={160}
                  autoFocus
                />
              </div>
              <div className="flex flex-col-reverse gap-2.5 pt-1 sm:flex-row sm:justify-end">
                <button type="button" className="btn btn-secondary" onClick={() => setNewFolderOpen(false)} disabled={newFolderBusy}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary" disabled={newFolderBusy}>
                  {newFolderBusy ? <Spinner className="h-4 w-4" /> : <FolderPlus className="h-4 w-4" />}
                  {newFolderBusy ? "Creating…" : "Create folder"}
                </button>
              </div>
            </form>
          </Modal>

          {/* Rename folder modal */}
          <Modal
            open={renameFolder !== null}
            onClose={() => (renameFolderBusy ? undefined : setRenameFolder(null))}
            title="Rename folder"
            maxWidth="max-w-md"
          >
            <form onSubmit={handleRenameFolder} className="space-y-4" noValidate>
              {renameFolderError && <Alert kind="error">{renameFolderError}</Alert>}
              <div>
                <label htmlFor="rename-folder-name" className="label">
                  Folder name
                </label>
                <input
                  id="rename-folder-name"
                  className="input"
                  value={renameFolderName}
                  onChange={(event) => setRenameFolderName(event.target.value)}
                  maxLength={160}
                  autoFocus
                />
              </div>
              <div className="flex flex-col-reverse gap-2.5 pt-1 sm:flex-row sm:justify-end">
                <button type="button" className="btn btn-secondary" onClick={() => setRenameFolder(null)} disabled={renameFolderBusy}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary" disabled={renameFolderBusy}>
                  {renameFolderBusy && <Spinner className="h-4 w-4" />}
                  {renameFolderBusy ? "Saving…" : "Save name"}
                </button>
              </div>
            </form>
          </Modal>

          {/* Rename / move file modal */}
          <Modal
            open={moveFile !== null}
            onClose={() => (moveBusy ? undefined : setMoveFile(null))}
            title="Rename or move file"
            description="Keep the file extension when renaming so the stored file type stays consistent."
            maxWidth="max-w-md"
          >
            <form onSubmit={handleMove} className="space-y-4" noValidate>
              {moveError && <Alert kind="error">{moveError}</Alert>}
              {moveFile && (
                <div className="flex items-center gap-2.5 rounded-xl bg-slate-50 px-3 py-2 text-xs text-slate-600">
                  <FormatIcon format={moveFile.file_format} size="sm" />
                  Currently in <strong>{allFolders.find((f) => f.id === moveFile.folder_id)?.folder_name ?? "All Files"}</strong>
                </div>
              )}
              <div>
                <label htmlFor="move-file-name" className="label">
                  Filename
                </label>
                <input
                  id="move-file-name"
                  className="input"
                  value={moveName}
                  onChange={(event) => setMoveName(event.target.value)}
                  maxLength={255}
                  autoFocus
                />
              </div>
              <div>
                <label htmlFor="move-file-folder" className="label">
                  Destination folder
                </label>
                <select
                  id="move-file-folder"
                  className="input"
                  value={moveTarget}
                  onChange={(event) => setMoveTarget(event.target.value)}
                  disabled={foldersLoading}
                >
                  <option value="root">All Files (root)</option>
                  {allFolders.map((folder) => (
                    <option key={folder.id} value={String(folder.id)}>
                      {folder.folder_name}
                    </option>
                  ))}
                </select>
                {foldersLoading && <p className="mt-1.5 text-xs text-slate-500">Loading folders…</p>}
              </div>
              <div className="flex flex-col-reverse gap-2.5 pt-1 sm:flex-row sm:justify-end">
                <button type="button" className="btn btn-secondary" onClick={() => setMoveFile(null)} disabled={moveBusy}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary" disabled={moveBusy || foldersLoading}>
                  {moveBusy && <Spinner className="h-4 w-4" />}
                  {moveBusy ? "Saving…" : "Save changes"}
                </button>
              </div>
            </form>
          </Modal>

          <ConfirmDialog
            open={deleteFile !== null}
            title="Delete encrypted file?"
            message={
              <>
                <strong className="text-ink">{deleteFile?.original_filename}</strong> and its encrypted blob will be
                permanently removed. This cannot be undone.
              </>
            }
            confirmLabel="Delete file"
            busy={deleteFileBusy}
            onConfirm={() => void handleDeleteFile()}
            onClose={() => setDeleteFile(null)}
          />

          <ConfirmDialog
            open={deleteFolder !== null}
            title="Delete folder?"
            message={
              <>
                <strong className="text-ink">{deleteFolder?.folder_name}</strong> will be permanently deleted together
                with every file and nested folder inside it. All of their encrypted blobs are removed too. This cannot
                be undone.
              </>
            }
            confirmLabel="Delete folder"
            busy={deleteFolderBusy}
            onConfirm={() => void handleDeleteFolder()}
            onClose={() => setDeleteFolder(null)}
          />
        </>
      )}
    </div>
  );
}
