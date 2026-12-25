import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { ArrowLeft, ShieldCheck, Sparkles, LockKeyhole } from "lucide-react";
import { Logo } from "./Logo";

export function AuthShell({
  title,
  subtitle,
  children,
  footer,
}: {
  title: string;
  subtitle: string;
  children: ReactNode;
  footer: ReactNode;
}) {
  return (
    <div className="relative flex min-h-screen items-center justify-center overflow-hidden bg-[#faf9ff] px-4 py-10">
      <div className="pointer-events-none absolute inset-0 -z-10">
        <div className="absolute -top-28 -left-24 h-96 w-96 rounded-full bg-brand-200/50 blur-3xl" />
        <div className="absolute top-1/2 -right-24 h-96 w-96 rounded-full bg-sky-200/50 blur-3xl" />
        <div className="absolute -bottom-28 left-1/3 h-80 w-80 rounded-full bg-accent-100/60 blur-3xl" />
      </div>

      <div className="grid w-full max-w-5xl overflow-hidden rounded-3xl border border-slate-200/80 bg-white shadow-lift lg:grid-cols-[1.05fr_1fr]">
        <aside className="relative hidden flex-col justify-between overflow-hidden bg-linear-to-br from-brand-700 via-brand-600 to-brand-900 p-10 text-white lg:flex">
          <div className="pointer-events-none absolute -top-20 -right-16 h-64 w-64 rounded-full bg-accent-400/30 blur-3xl" />
          <div className="pointer-events-none absolute -bottom-24 -left-16 h-64 w-64 rounded-full bg-sky-300/25 blur-3xl" />
          <Link to="/" className="relative inline-flex w-fit" aria-label="SmartReport AI home">
            <Logo light />
          </Link>
          <div className="relative">
            <h2 className="text-3xl leading-tight font-extrabold tracking-tight">
              One workspace for documents, checklists and private files.
            </h2>
            <p className="mt-4 max-w-sm text-sm leading-relaxed text-brand-100">
              Real conversions with OCR when needed, optional AI grammar improvement, smart checklists and an
              AES-256-GCM encrypted vault — all under your own account.
            </p>
            <ul className="mt-8 space-y-3.5 text-sm text-brand-50">
              <li className="flex items-center gap-3">
                <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-white/12 ring-1 ring-white/20">
                  <Sparkles className="h-4 w-4 text-orange-200" />
                </span>
                Convert documents, slides, spreadsheets and images
              </li>
              <li className="flex items-center gap-3">
                <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-white/12 ring-1 ring-white/20">
                  <ShieldCheck className="h-4 w-4 text-emerald-200" />
                </span>
                Track tasks with progress that persists
              </li>
              <li className="flex items-center gap-3">
                <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-white/12 ring-1 ring-white/20">
                  <LockKeyhole className="h-4 w-4 text-sky-200" />
                </span>
                Keep sensitive files encrypted at rest
              </li>
            </ul>
          </div>
          <p className="relative text-xs text-brand-200">Your data stays yours. Each account is fully isolated.</p>
        </aside>

        <section className="flex flex-col justify-center p-6 sm:p-10">
          <Link
            to="/"
            className="mb-6 inline-flex w-fit items-center gap-1.5 text-sm font-semibold text-slate-500 transition hover:text-brand-700"
          >
            <ArrowLeft className="h-4 w-4" />
            Back to home
          </Link>
          <div className="mb-5 lg:hidden">
            <Logo />
          </div>
          <h1 className="text-2xl font-extrabold tracking-tight text-ink">{title}</h1>
          <p className="mt-1.5 text-sm leading-relaxed text-slate-500">{subtitle}</p>
          <div className="mt-7">{children}</div>
          <div className="mt-6 text-center text-sm text-slate-500">{footer}</div>
        </section>
      </div>
    </div>
  );
}
