import { Link } from "react-router-dom";
import {
  ArrowLeftRight,
  BrainCircuit,
  CheckCircle2,
  FileSearch,
  ListChecks,
  LockKeyhole,
  ScanText,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { Logo } from "../components/Logo";
import { useAuth } from "../context/AuthContext";

const FEATURES = [
  {
    icon: ArrowLeftRight,
    color: "bg-brand-50 text-brand-600 ring-brand-100",
    title: "Universal Document Converter",
    body: "Convert documents, presentations, spreadsheets and images across formats — with real OCR when a file contains no text layer.",
  },
  {
    icon: ScanText,
    color: "bg-sky-50 text-sky-600 ring-sky-100",
    title: "OCR & image intelligence",
    body: "Turn scans and photos into editable text, slides or spreadsheets. Table images become real spreadsheet cells, not pasted pictures.",
  },
  {
    icon: BrainCircuit,
    color: "bg-accent-50 text-accent-600 ring-accent-100",
    title: "Optional AI grammar correction",
    body: "Improve English grammar in extracted natural-language text only — formulas and numbers are never sent to the AI or modified.",
  },
  {
    icon: ListChecks,
    color: "bg-mint-50 text-mint-600 ring-mint-100",
    title: "Smart Checklist Manager",
    body: "Create multiple checklists, add tasks, tick them off and watch live progress. Everything is saved to your account automatically.",
  },
  {
    icon: LockKeyhole,
    color: "bg-brand-50 text-brand-600 ring-brand-100",
    title: "Encrypted Secure Storage",
    body: "Your own vault protected by AES-256-GCM encryption with keys derived from your vault password using Argon2id.",
  },
  {
    icon: ShieldCheck,
    color: "bg-sky-50 text-sky-600 ring-sky-100",
    title: "Private by design",
    body: "Every conversion, checklist, folder and file is isolated to your account. Sessions are protected with HttpOnly cookies and rate limiting.",
  },
];

const STEPS = [
  {
    icon: FileSearch,
    title: "1. Upload any supported file",
    body: "We inspect the real file signature — not just the extension — before anything is processed.",
  },
  {
    icon: Sparkles,
    title: "2. Choose a verified conversion",
    body: "Only compatible outputs are offered, each with its engine and limitations disclosed up front.",
  },
  {
    icon: CheckCircle2,
    title: "3. Download the real result",
    body: "You get the actual converted file. If something cannot be done, you get a clear explanation instead.",
  },
];

export function LandingPage() {
  const { user } = useAuth();
  return (
    <div className="min-h-screen overflow-x-hidden bg-[#faf9ff]">
      <div className="pointer-events-none fixed inset-0 -z-10">
        <div className="absolute -top-32 -right-24 h-[28rem] w-[28rem] rounded-full bg-brand-200/50 blur-3xl" />
        <div className="absolute top-1/3 -left-32 h-96 w-96 rounded-full bg-sky-200/50 blur-3xl" />
        <div className="absolute -bottom-32 right-1/3 h-96 w-96 rounded-full bg-accent-100/60 blur-3xl" />
      </div>

      <header className="mx-auto flex max-w-6xl items-center justify-between px-5 py-6 sm:px-8">
        <Link to="/" aria-label="SmartReport AI home">
          <Logo />
        </Link>
        <nav className="flex items-center gap-2.5">
          {user ? (
            <Link to="/dashboard" className="btn btn-primary">
              Open dashboard
            </Link>
          ) : (
            <>
              <Link to="/login" className="btn btn-secondary">
                Log in
              </Link>
              <Link to="/register" className="btn btn-primary">
                Create account
              </Link>
            </>
          )}
        </nav>
      </header>

      <main>
        <section className="mx-auto max-w-6xl px-5 pt-10 pb-16 sm:px-8 sm:pt-16">
          <div className="mx-auto max-w-3xl text-center">
            <span className="badge badge-purple mx-auto mb-6 px-3.5 py-1.5 text-xs">
              <Sparkles className="h-3.5 w-3.5" />
              Convert · OCR · Checklists · Encrypted storage
            </span>
            <h1 className="text-4xl leading-[1.08] font-extrabold tracking-tight text-ink sm:text-6xl">
              Documents, data and checklists —{" "}
              <span className="text-gradient">all in one smart workspace.</span>
            </h1>
            <p className="mx-auto mt-6 max-w-2xl text-base leading-relaxed text-slate-600 sm:text-lg">
              SmartReport AI converts real files into the formats you need, reads text and tables from images with OCR,
              can polish English grammar with AI, and keeps private files inside your own encrypted vault.
            </p>
            <div className="mt-9 flex flex-col items-center justify-center gap-3 sm:flex-row">
              <Link to={user ? "/dashboard" : "/register"} className="btn btn-primary btn-lg w-full sm:w-auto">
                {user ? "Go to your dashboard" : "Get started — it's free"}
              </Link>
              <Link to={user ? "/converter" : "/login"} className="btn btn-secondary btn-lg w-full sm:w-auto">
                {user ? "Open the converter" : "I already have an account"}
              </Link>
            </div>
            <p className="mt-4 text-xs text-slate-500">
              PDF, Word, PowerPoint, Excel, CSV, images and more. No fake results — real files in, real files out.
            </p>
          </div>

          <div className="mt-16 grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
            {FEATURES.map((feature) => (
              <div key={feature.title} className="card card-hover p-6">
                <span className={`mb-4 inline-flex h-11 w-11 items-center justify-center rounded-2xl ring-1 ring-inset ${feature.color}`}>
                  <feature.icon className="h-5 w-5" />
                </span>
                <h2 className="text-base font-bold text-ink">{feature.title}</h2>
                <p className="mt-2 text-sm leading-relaxed text-slate-600">{feature.body}</p>
              </div>
            ))}
          </div>
        </section>

        <section className="border-y border-slate-200/70 bg-white/70 backdrop-blur">
          <div className="mx-auto max-w-6xl px-5 py-14 sm:px-8">
            <div className="mb-9 text-center">
              <p className="section-label mb-2">How it works</p>
              <h2 className="text-2xl font-extrabold tracking-tight text-ink sm:text-3xl">Honest processing, end to end</h2>
            </div>
            <div className="grid gap-5 md:grid-cols-3">
              {STEPS.map((step) => (
                <div key={step.title} className="rounded-2xl border border-slate-200/80 bg-white p-6 shadow-soft">
                  <span className="mb-4 inline-flex h-10 w-10 items-center justify-center rounded-xl bg-linear-to-br from-brand-500 to-brand-700 text-white shadow-[0_10px_22px_-12px_rgba(109,40,217,0.9)]">
                    <step.icon className="h-5 w-5" />
                  </span>
                  <h3 className="text-base font-bold text-ink">{step.title}</h3>
                  <p className="mt-2 text-sm leading-relaxed text-slate-600">{step.body}</p>
                </div>
              ))}
            </div>
          </div>
        </section>

        <section className="mx-auto max-w-4xl px-5 py-16 text-center sm:px-8">
          <div className="relative overflow-hidden rounded-3xl bg-linear-to-br from-brand-700 via-brand-600 to-brand-900 px-6 py-12 text-white shadow-lift sm:px-12">
            <div className="pointer-events-none absolute -top-16 -right-10 h-56 w-56 rounded-full bg-accent-400/30 blur-3xl" />
            <div className="pointer-events-none absolute -bottom-20 -left-10 h-56 w-56 rounded-full bg-sky-300/25 blur-3xl" />
            <h2 className="relative text-2xl font-extrabold tracking-tight sm:text-3xl">Ready to work smarter with your documents?</h2>
            <p className="relative mx-auto mt-3 max-w-xl text-sm leading-relaxed text-brand-100 sm:text-base">
              Create your account in seconds and start converting files, tracking tasks and protecting sensitive
              documents right away.
            </p>
            <div className="relative mt-7 flex flex-col items-center justify-center gap-3 sm:flex-row">
              <Link to={user ? "/dashboard" : "/register"} className="btn btn-accent btn-lg w-full sm:w-auto">
                {user ? "Open dashboard" : "Create your free account"}
              </Link>
              {!user && (
                <Link to="/login" className="btn btn-lg w-full border border-white/25 bg-white/10 text-white hover:bg-white/20 sm:w-auto">
                  Log in
                </Link>
              )}
            </div>
          </div>
        </section>
      </main>

      <footer className="border-t border-slate-200/70 bg-white/60">
        <div className="mx-auto flex max-w-6xl flex-col items-center justify-between gap-3 px-5 py-6 text-xs text-slate-500 sm:flex-row sm:px-8">
          <Logo compact />
          <p>SmartReport AI — real conversion, real encryption, no fabricated results.</p>
        </div>
      </footer>
    </div>
  );
}
