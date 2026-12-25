import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import {
  AtSign,
  CalendarDays,
  Check,
  KeyRound,
  Save,
  ShieldCheck,
  UserRound,
} from "lucide-react";
import {
  Alert,
  PageHeader,
  PasswordField,
  Spinner,
} from "../components/ui";
import { useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";
import { api, errorMessage } from "../lib/api";
import { formatDate, initials } from "../lib/format";
import type { AuthResponse, User, VaultStatus } from "../lib/types";

export function ProfilePage() {
  const { user, setUser } = useAuth();
  const toast = useToast();

  const [fullName, setFullName] = useState(user?.full_name ?? "");
  const [nameBusy, setNameBusy] = useState(false);
  const [nameError, setNameError] = useState<string | null>(null);

  const [vault, setVault] = useState<VaultStatus | null>(null);
  useEffect(() => {
    setFullName(user?.full_name ?? "");
  }, [user?.full_name]);

  useEffect(() => {
    let cancelled = false;
    api
      .get<VaultStatus>("/api/vault/status")
      .then((status) => {
        if (!cancelled) setVault(status);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [passwordBusy, setPasswordBusy] = useState(false);
  const [passwordError, setPasswordError] = useState<string | null>(null);

  if (!user) return null;

  const nameChanged = fullName.trim() !== user.full_name;

  async function handleNameSave(event: FormEvent) {
    event.preventDefault();
    if (nameBusy) return;
    setNameError(null);
    if (fullName.trim().length < 2) {
      setNameError("Full name must be at least 2 characters long.");
      return;
    }
    if (!nameChanged) return;
    setNameBusy(true);
    try {
      const updated = await api.put<User>("/api/auth/profile", { full_name: fullName.trim() });
      setUser(updated);
      toast.success("Your profile has been updated.");
    } catch (err) {
      setNameError(errorMessage(err));
    } finally {
      setNameBusy(false);
    }
  }

  const newStrong = newPassword.length >= 8 && /[A-Za-z]/.test(newPassword) && /\d/.test(newPassword);
  const newDiffers = newPassword.length > 0 && newPassword !== currentPassword;

  async function handlePasswordChange(event: FormEvent) {
    event.preventDefault();
    if (passwordBusy) return;
    setPasswordError(null);
    if (!currentPassword) {
      setPasswordError("Enter your current password.");
      return;
    }
    if (!newStrong) {
      setPasswordError("New password must be at least 8 characters and contain a letter and a number.");
      return;
    }
    if (!newDiffers) {
      setPasswordError("New password must be different from your current password.");
      return;
    }
    if (newPassword !== confirmPassword) {
      setPasswordError("New password and confirmation do not match.");
      return;
    }
    setPasswordBusy(true);
    try {
      const response = await api.post<AuthResponse>("/api/auth/change-password", {
        current_password: currentPassword,
        new_password: newPassword,
        confirm_password: confirmPassword,
      });
      setUser(response.user);
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      toast.success("Password changed. Other sessions have been signed out.");
    } catch (err) {
      setPasswordError(errorMessage(err));
    } finally {
      setPasswordBusy(false);
    }
  }

  return (
    <div className="animate-fade-up">
      <PageHeader
        eyebrow="Account"
        title="Profile & security"
        description="Manage your account details, change your password and review the protection on your workspace."
      />

      <section className="card mb-5 flex flex-col items-start gap-5 p-5 sm:flex-row sm:items-center sm:p-6">
        <span className="flex h-20 w-20 shrink-0 items-center justify-center rounded-3xl bg-linear-to-br from-brand-500 via-brand-600 to-brand-800 text-2xl font-extrabold text-white shadow-[0_16px_32px_-16px_rgba(109,40,217,0.8)]">
          {initials(user.full_name)}
        </span>
        <div className="min-w-0 flex-1">
          <h2 className="text-xl font-extrabold tracking-tight text-ink break-words">{user.full_name}</h2>
          <p className="mt-1 flex items-center gap-1.5 text-sm text-slate-500">
            <AtSign className="h-4 w-4" />
            <span className="truncate">{user.email}</span>
          </p>
          <div className="mt-3 flex flex-wrap gap-2 text-xs">
            <span className="badge badge-purple">
              <UserRound className="h-3 w-3" />
              Account #{user.id}
            </span>
            <span className="badge badge-slate">
              <CalendarDays className="h-3 w-3" />
              Member since {formatDate(user.created_at)}
            </span>
            <span className={`badge ${vault?.configured || user.vault_configured ? "badge-green" : "badge-orange"}`}>
              <ShieldCheck className="h-3 w-3" />
              {vault?.configured || user.vault_configured
                ? vault?.unlocked
                  ? "Vault configured · unlocked"
                  : "Vault configured · locked"
                : "Vault not set up"}
            </span>
          </div>
        </div>
        <Link to="/storage" className="btn btn-secondary shrink-0">
          <ShieldCheck className="h-4 w-4" />
          Secure Storage
        </Link>
      </section>

      <div className="grid gap-5 lg:grid-cols-2">
        {/* Profile */}
        <section className="card p-5 sm:p-6">
          <div className="mb-4 flex items-center gap-2.5">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-brand-50 text-brand-600 ring-1 ring-brand-100 ring-inset">
              <UserRound className="h-4 w-4" />
            </span>
            <div>
              <h2 className="text-base font-bold text-ink">Profile details</h2>
              <p className="text-xs text-slate-500">Your display name is shown on your dashboard.</p>
            </div>
          </div>
          <form onSubmit={handleNameSave} className="space-y-4" noValidate>
            {nameError && <Alert kind="error">{nameError}</Alert>}
            <div>
              <label htmlFor="profile-full-name" className="label">
                Full name
              </label>
              <input
                id="profile-full-name"
                className="input"
                value={fullName}
                onChange={(event) => setFullName(event.target.value)}
                maxLength={120}
                autoComplete="name"
              />
            </div>
            <div>
              <label htmlFor="profile-email" className="label">
                Email address
              </label>
              <input
                id="profile-email"
                className="input bg-slate-50 text-slate-500"
                value={user.email}
                readOnly
                disabled
                aria-describedby="profile-email-hint"
              />
              <p id="profile-email-hint" className="mt-1.5 text-xs text-slate-500">
                Your email identifies your account and cannot be changed here.
              </p>
            </div>
            <button type="submit" className="btn btn-primary" disabled={nameBusy || !nameChanged}>
              {nameBusy ? <Spinner className="h-4 w-4" /> : <Save className="h-4 w-4" />}
              {nameBusy ? "Saving…" : "Save profile"}
            </button>
          </form>
        </section>

        {/* Password */}
        <section className="card p-5 sm:p-6">
          <div className="mb-4 flex items-center gap-2.5">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-accent-50 text-accent-600 ring-1 ring-accent-100 ring-inset">
              <KeyRound className="h-4 w-4" />
            </span>
            <div>
              <h2 className="text-base font-bold text-ink">Change password</h2>
              <p className="text-xs text-slate-500">Changing your password signs out every other session.</p>
            </div>
          </div>
          <form onSubmit={handlePasswordChange} className="space-y-4" noValidate>
            {passwordError && <Alert kind="error">{passwordError}</Alert>}
            <PasswordField
              label="Current password"
              value={currentPassword}
              onChange={setCurrentPassword}
              autoComplete="current-password"
              placeholder="Enter your current password"
            />
            <PasswordField
              label="New password"
              value={newPassword}
              onChange={setNewPassword}
              autoComplete="new-password"
              placeholder="At least 8 characters with a letter and a number"
            />
            <PasswordField
              label="Confirm new password"
              value={confirmPassword}
              onChange={setConfirmPassword}
              autoComplete="new-password"
              placeholder="Repeat your new password"
            />
            <ul className="flex flex-wrap gap-x-4 gap-y-1.5 text-xs text-slate-500">
              <li className={`inline-flex items-center gap-1.5 ${newStrong ? "font-semibold text-mint-700" : ""}`}>
                <span className={`flex h-4 w-4 items-center justify-center rounded-full ${newStrong ? "bg-mint-100 text-mint-700" : "bg-slate-100 text-slate-400"}`}>
                  <Check className="h-3 w-3" />
                </span>
                At least 8 chars, letter + number
              </li>
              <li className={`inline-flex items-center gap-1.5 ${newDiffers ? "font-semibold text-mint-700" : ""}`}>
                <span className={`flex h-4 w-4 items-center justify-center rounded-full ${newDiffers ? "bg-mint-100 text-mint-700" : "bg-slate-100 text-slate-400"}`}>
                  <Check className="h-3 w-3" />
                </span>
                Different from current
              </li>
            </ul>
            <button type="submit" className="btn btn-primary" disabled={passwordBusy}>
              {passwordBusy ? <Spinner className="h-4 w-4" /> : <KeyRound className="h-4 w-4" />}
              {passwordBusy ? "Updating password…" : "Update password"}
            </button>
          </form>
        </section>
      </div>

      <section className="card mt-5 p-5 sm:p-6">
        <h2 className="text-base font-bold text-ink">How your account is protected</h2>
        <div className="mt-4 grid gap-3.5 sm:grid-cols-3">
          {[
            {
              title: "Argon2id password hashing",
              body: "Account passwords and your vault password are stored only as Argon2id hashes — never in plain text.",
            },
            {
              title: "Private, isolated workspace",
              body: "Every conversion, checklist, folder and encrypted file is scoped to your user ID. Other accounts cannot see or reach it.",
            },
            {
              title: "Abuse & session safeguards",
              body: "Login, vault unlock and uploads are rate limited. Sessions use signed tokens in HttpOnly cookies and are invalidated when you change password or log out.",
            },
          ].map((item) => (
            <div key={item.title} className="rounded-2xl border border-slate-200 bg-slate-50/60 p-4">
              <p className="flex items-center gap-1.5 text-sm font-bold text-ink">
                <Check className="h-4 w-4 text-mint-600" />
                {item.title}
              </p>
              <p className="mt-1.5 text-xs leading-relaxed text-slate-600">{item.body}</p>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
