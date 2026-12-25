import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { ArrowLeft, KeyRound, Lock, LockOpen, ShieldCheck } from "lucide-react";
import { Alert, PageLoader, PasswordField, Spinner } from "../components/ui";
import { useToast } from "../context/ToastContext";
import { api, errorMessage } from "../lib/api";
import type { VaultStatus } from "../lib/types";

export function VaultUnlockPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const toast = useToast();
  const from = (location.state as { from?: string } | null)?.from;

  const [vault, setVault] = useState<VaultStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [locking, setLocking] = useState(false);

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      const status = await api.get<VaultStatus>("/api/vault/status");
      setVault(status);
    } catch (err) {
      setLoadError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function handleUnlock(event: FormEvent) {
    event.preventDefault();
    if (busy || !vault?.configured) return;
    if (!password) {
      setError("Enter your vault password.");
      return;
    }
    setError(null);
    setBusy(true);
    try {
      const status = await api.post<VaultStatus>("/api/vault/unlock", { password });
      setVault(status);
      setPassword("");
      toast.success("Vault unlocked.");
      const target = from && from.startsWith("/") && !from.startsWith("/vault/unlock") ? from : "/storage";
      navigate(target, { replace: true });
    } catch (err) {
      setError(errorMessage(err));
      setPassword("");
    } finally {
      setBusy(false);
    }
  }

  async function handleLock() {
    if (locking) return;
    setLocking(true);
    try {
      const status = await api.post<VaultStatus>("/api/vault/lock");
      setVault(status);
      toast.success("Vault locked.");
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setLocking(false);
    }
  }

  if (loading) return <PageLoader label="Checking your vault…" />;

  return (
    <div className="mx-auto max-w-xl animate-fade-up">
      <Link
        to="/storage"
        className="mb-5 inline-flex items-center gap-1.5 text-sm font-semibold text-slate-500 transition hover:text-brand-700"
      >
        <ArrowLeft className="h-4 w-4" />
        Back to Secure Storage
      </Link>

      {loadError && (
        <div className="mb-4">
          <Alert kind="error">
            {loadError}{" "}
            <button type="button" className="font-semibold underline" onClick={() => void load()}>
              Retry
            </button>
          </Alert>
        </div>
      )}

      {vault && (
        <div className="card overflow-hidden">
          <div
            className={`relative overflow-hidden px-6 py-8 text-center text-white ${
              !vault.configured
                ? "bg-linear-to-br from-slate-600 via-slate-700 to-slate-900"
                : vault.unlocked
                  ? "bg-linear-to-br from-mint-500 via-mint-600 to-emerald-800"
                  : "bg-linear-to-br from-brand-700 via-brand-600 to-brand-900"
            }`}
          >
            <div className="pointer-events-none absolute -top-16 -right-10 h-48 w-48 rounded-full bg-white/10 blur-3xl" />
            <div className="pointer-events-none absolute -bottom-20 -left-10 h-48 w-48 rounded-full bg-accent-300/25 blur-3xl" />
            <span className="relative mx-auto mb-4 flex h-16 w-16 items-center justify-center rounded-2xl bg-white/12 ring-1 ring-white/25">
              {!vault.configured ? (
                <ShieldCheck className="h-8 w-8" />
              ) : vault.unlocked ? (
                <LockOpen className="h-8 w-8" />
              ) : (
                <Lock className="h-8 w-8" />
              )}
            </span>
            <h1 className="relative text-2xl font-extrabold tracking-tight">
              {!vault.configured ? "Vault not set up yet" : vault.unlocked ? "Vault is unlocked" : "Unlock your vault"}
            </h1>
            <p className="relative mx-auto mt-2 max-w-md text-sm leading-relaxed text-white/80">
              {!vault.configured
                ? "Create a vault password in Secure Storage to start encrypting and storing private files."
                : vault.unlocked
                  ? "Your encryption key is loaded in server memory for this session. You can open your files or lock the vault now."
                  : "Your files are encrypted with AES-256-GCM. Enter your vault password to derive the key in memory and unlock them."}
            </p>
          </div>

          <div className="p-6">
            {vault.configured && (
              <div className="mb-5 flex flex-wrap items-center justify-center gap-2 text-xs">
                <span className="badge badge-purple">
                  <ShieldCheck className="h-3 w-3" />
                  {vault.encryption_algorithm ?? "AES-256-GCM"}
                </span>
                <span className="badge badge-blue">KDF {vault.kdf ?? "Argon2id"}</span>
                {vault.auto_lock_minutes && (
                  <span className="badge badge-slate">Auto-lock {vault.auto_lock_minutes} min idle</span>
                )}
              </div>
            )}

            {!vault.configured && (
              <div className="space-y-4 text-center">
                <p className="text-sm leading-relaxed text-slate-600">
                  Secure Storage is protected by a dedicated vault password. You will choose it once during setup —
                  your account password is never used to encrypt files.
                </p>
                <Link to="/storage" className="btn btn-primary w-full">
                  <KeyRound className="h-4 w-4" />
                  Go to Secure Storage setup
                </Link>
              </div>
            )}

            {vault.configured && vault.unlocked && (
              <div className="flex flex-col gap-2.5 sm:flex-row">
                <Link to="/storage" className="btn btn-primary flex-1">
                  <LockOpen className="h-4 w-4" />
                  Open Secure Storage
                </Link>
                <button type="button" className="btn btn-secondary flex-1" onClick={() => void handleLock()} disabled={locking}>
                  {locking ? <Spinner className="h-4 w-4" /> : <Lock className="h-4 w-4" />}
                  {locking ? "Locking…" : "Lock vault now"}
                </button>
              </div>
            )}

            {vault.configured && !vault.unlocked && (
              <form onSubmit={handleUnlock} className="space-y-4" noValidate>
                {error && <Alert kind="error">{error}</Alert>}
                <PasswordField
                  label="Vault password"
                  value={password}
                  onChange={setPassword}
                  autoComplete="off"
                  placeholder="Enter your vault password"
                  hint="Repeated attempts are rate limited (10 per minute per IP)."
                />
                <button type="submit" className="btn btn-primary w-full" disabled={busy}>
                  {busy ? <Spinner className="h-4 w-4" /> : <KeyRound className="h-4 w-4" />}
                  {busy ? "Deriving key & unlocking…" : "Unlock vault"}
                </button>
                <p className="text-center text-xs leading-relaxed text-slate-500">
                  Forgot your vault password? It cannot be recovered or reset — the encryption key exists only while
                  the vault is unlocked.
                </p>
              </form>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
