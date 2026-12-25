import { useMemo, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Check, UserPlus } from "lucide-react";
import { AuthShell } from "../components/AuthShell";
import { Alert, PasswordField, Spinner } from "../components/ui";
import { useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";
import { errorMessage } from "../lib/api";

function passwordChecks(password: string) {
  return [
    { label: "At least 8 characters", ok: password.length >= 8 },
    { label: "Contains a letter and a number", ok: /[A-Za-z]/.test(password) && /\d/.test(password) },
  ];
}

export function RegisterPage() {
  const { register } = useAuth();
  const toast = useToast();
  const navigate = useNavigate();

  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const checks = useMemo(() => passwordChecks(password), [password]);
  const mismatch = confirm.length > 0 && confirm !== password;

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setError(null);
    if (fullName.trim().length < 2) {
      setError("Please enter your full name (at least 2 characters).");
      return;
    }
    if (!checks.every((check) => check.ok)) {
      setError("Password must be at least 8 characters and contain a letter and a number.");
      return;
    }
    if (password !== confirm) {
      setError("Passwords do not match.");
      return;
    }
    setBusy(true);
    try {
      const user = await register({
        full_name: fullName.trim(),
        email: email.trim(),
        password,
        confirm_password: confirm,
      });
      toast.success(`Welcome to SmartReport AI, ${user.full_name.split(" ")[0]}!`);
      navigate("/dashboard", { replace: true });
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthShell
      title="Create your account"
      subtitle="Start converting documents, managing checklists and protecting files in your own encrypted vault."
      footer={
        <>
          Already have an account?{" "}
          <Link to="/login" className="font-semibold text-brand-700 hover:underline">
            Log in
          </Link>
        </>
      }
    >
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        {error && <Alert kind="error">{error}</Alert>}
        <div>
          <label htmlFor="register-name" className="label">
            Full name
          </label>
          <input
            id="register-name"
            type="text"
            className="input"
            placeholder="Ada Lovelace"
            value={fullName}
            onChange={(event) => setFullName(event.target.value)}
            autoComplete="name"
            maxLength={120}
            required
            autoFocus
          />
        </div>
        <div>
          <label htmlFor="register-email" className="label">
            Email address
          </label>
          <input
            id="register-email"
            type="email"
            className="input"
            placeholder="you@example.com"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            autoComplete="email"
            required
          />
        </div>
        <PasswordField
          label="Password"
          value={password}
          onChange={setPassword}
          autoComplete="new-password"
          placeholder="Create a strong password"
          hint="At least 8 characters, including a letter and a number."
        />
        <ul className="flex flex-wrap gap-x-4 gap-y-1.5 text-xs text-slate-500">
          {checks.map((check) => (
            <li key={check.label} className={`inline-flex items-center gap-1.5 ${check.ok ? "font-semibold text-mint-700" : ""}`}>
              <span
                className={`flex h-4 w-4 items-center justify-center rounded-full ${
                  check.ok ? "bg-mint-100 text-mint-700" : "bg-slate-100 text-slate-400"
                }`}
              >
                <Check className="h-3 w-3" />
              </span>
              {check.label}
            </li>
          ))}
        </ul>
        <PasswordField
          label="Confirm password"
          value={confirm}
          onChange={setConfirm}
          autoComplete="new-password"
          placeholder="Repeat your password"
          name="confirm_password"
        />
        {mismatch && (
          <p className="-mt-1 text-xs font-medium text-rose-600">Passwords do not match yet.</p>
        )}
        <button type="submit" className="btn btn-primary w-full" disabled={busy}>
          {busy ? <Spinner className="h-4 w-4" /> : <UserPlus className="h-4 w-4" />}
          {busy ? "Creating your account…" : "Create account"}
        </button>
      </form>
    </AuthShell>
  );
}
