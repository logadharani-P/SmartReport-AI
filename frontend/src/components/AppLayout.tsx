import { useEffect, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import {
  ArrowLeftRight,
  LayoutDashboard,
  ListChecks,
  Lock,
  LogOut,
  Menu,
  ShieldCheck,
  Unlock,
  UserRound,
  X,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";
import { api } from "../lib/api";
import { initials } from "../lib/format";
import type { VaultStatus } from "../lib/types";
import { Logo, LogoMark } from "./Logo";

const NAV_ITEMS = [
  { to: "/dashboard", label: "Dashboard", icon: LayoutDashboard, end: true },
  { to: "/converter", label: "Converter", icon: ArrowLeftRight, end: false },
  { to: "/checklists", label: "Checklists", icon: ListChecks, end: false },
  { to: "/storage", label: "Secure Storage", icon: ShieldCheck, end: false },
];

function navClass({ isActive }: { isActive: boolean }) {
  return `nav-link ${isActive ? "nav-link-active" : ""}`;
}

function VaultPill({ vault }: { vault: VaultStatus | null }) {
  if (!vault) {
    return (
      <div className="rounded-2xl border border-slate-200 bg-slate-50/80 p-3.5">
        <div className="flex items-center gap-2 text-sm font-semibold text-slate-600">
          <Lock className="h-4 w-4" />
          Vault
        </div>
        <p className="mt-1 text-xs leading-relaxed text-slate-500">Checking your vault status…</p>
      </div>
    );
  }
  if (!vault.configured) {
    return (
      <Link
        to="/storage"
        className="block rounded-2xl border border-accent-200 bg-accent-50/70 p-3.5 transition hover:bg-accent-50"
      >
        <div className="flex items-center gap-2 text-sm font-bold text-accent-700">
          <Lock className="h-4 w-4" />
          Vault not set up
        </div>
        <p className="mt-1 text-xs leading-relaxed text-accent-700/80">
          Create a vault password in Secure Storage to protect your files.
        </p>
      </Link>
    );
  }
  if (!vault.unlocked) {
    return (
      <Link
        to="/vault/unlock"
        className="block rounded-2xl border border-accent-200 bg-accent-50/70 p-3.5 transition hover:bg-accent-50"
      >
        <div className="flex items-center gap-2 text-sm font-bold text-accent-700">
          <Lock className="h-4 w-4" />
          Vault locked
        </div>
        <p className="mt-1 text-xs leading-relaxed text-accent-700/80">
          Enter your vault password to access encrypted files.
        </p>
      </Link>
    );
  }
  return (
    <Link
      to="/storage"
      className="block rounded-2xl border border-mint-200 bg-mint-50/80 p-3.5 transition hover:bg-mint-50"
    >
      <div className="flex items-center gap-2 text-sm font-bold text-mint-700">
        <Unlock className="h-4 w-4" />
        Vault unlocked
      </div>
      <p className="mt-1 text-xs leading-relaxed text-mint-700/80">
        AES-256-GCM encryption active. Auto-locks after {vault.auto_lock_minutes ?? 15} min of inactivity.
      </p>
    </Link>
  );
}

export function AppLayout() {
  const { user, logout } = useAuth();
  const toast = useToast();
  const navigate = useNavigate();
  const location = useLocation();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [vault, setVault] = useState<VaultStatus | null>(null);

  useEffect(() => {
    setMobileOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    let cancelled = false;
    api
      .get<VaultStatus>("/api/vault/status")
      .then((status) => {
        if (!cancelled) setVault(status);
      })
      .catch(() => {
        /* sidebar indicator is non-critical */
      });
    return () => {
      cancelled = true;
    };
  }, [location.pathname]);

  useEffect(() => {
    if (!mobileOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMobileOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [mobileOpen]);

  async function handleLogout() {
    await logout();
    toast.success("You have been logged out.");
    navigate("/login", { replace: true });
  }

  if (!user) return null;

  const sidebarContent = (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-6 pt-6 pb-5">
        <Link to="/dashboard" aria-label="SmartReport AI dashboard">
          <Logo />
        </Link>
      </div>

      <nav className="flex-1 space-y-1 overflow-y-auto px-4" aria-label="Main navigation">
        <p className="section-label px-3.5 pt-2 pb-2">Workspace</p>
        {NAV_ITEMS.map((item) => (
          <NavLink key={item.to} to={item.to} end={item.end} className={navClass}>
            <item.icon className="h-[18px] w-[18px] shrink-0" />
            {item.label}
          </NavLink>
        ))}
        <p className="section-label px-3.5 pt-6 pb-2">Account</p>
        <NavLink to="/profile" className={navClass}>
          <UserRound className="h-[18px] w-[18px] shrink-0" />
          Profile &amp; security
        </NavLink>
      </nav>

      <div className="space-y-3 border-t border-slate-100 p-4">
        <VaultPill vault={vault} />
        <div className="flex items-center gap-3 rounded-2xl bg-slate-50/80 px-3 py-2.5">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-linear-to-br from-brand-500 to-brand-700 text-xs font-extrabold text-white">
            {initials(user.full_name)}
          </span>
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-bold text-ink">{user.full_name}</p>
            <p className="truncate text-xs text-slate-500">{user.email}</p>
          </div>
          <button
            type="button"
            onClick={handleLogout}
            className="btn-icon shrink-0 hover:bg-rose-50 hover:text-rose-600"
            title="Log out"
            aria-label="Log out"
          >
            <LogOut className="h-4 w-4" />
          </button>
        </div>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen">
      {/* Desktop sidebar */}
      <aside className="fixed inset-y-0 left-0 z-40 hidden w-72 border-r border-slate-200/80 bg-white/95 backdrop-blur lg:block">
        {sidebarContent}
      </aside>

      {/* Mobile top bar */}
      <header className="sticky top-0 z-30 flex items-center justify-between border-b border-slate-200/80 bg-white/90 px-4 py-3 backdrop-blur lg:hidden">
        <button
          type="button"
          onClick={() => setMobileOpen(true)}
          className="btn-icon"
          aria-label="Open navigation menu"
          aria-expanded={mobileOpen}
        >
          <Menu className="h-5 w-5" />
        </button>
        <Link to="/dashboard" aria-label="SmartReport AI dashboard">
          <span className="inline-flex items-center gap-2">
            <LogoMark className="h-8 w-8" />
            <span className="text-base font-extrabold tracking-tight text-ink">
              SmartReport<span className="ml-1 rounded-md bg-accent-50 px-1 py-0.5 text-[0.65rem] font-extrabold text-accent-600">AI</span>
            </span>
          </span>
        </Link>
        <Link
          to="/profile"
          className="flex h-9 w-9 items-center justify-center rounded-xl bg-linear-to-br from-brand-500 to-brand-700 text-xs font-extrabold text-white"
          aria-label="Open profile"
        >
          {initials(user.full_name)}
        </Link>
      </header>

      {/* Mobile drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 lg:hidden">
          <div
            className="absolute inset-0 animate-fade-in bg-slate-900/45 backdrop-blur-[2px]"
            onClick={() => setMobileOpen(false)}
            aria-hidden="true"
          />
          <div className="absolute inset-y-0 left-0 w-72 max-w-[85vw] animate-fade-in overflow-y-auto bg-white shadow-lift">
            <button
              type="button"
              onClick={() => setMobileOpen(false)}
              className="btn-icon absolute top-5 right-4 z-10"
              aria-label="Close navigation menu"
            >
              <X className="h-5 w-5" />
            </button>
            {sidebarContent}
          </div>
        </div>
      )}

      {/* Main content */}
      <div className="lg:pl-72">
        <div aria-hidden="true" className="pointer-events-none fixed inset-0 -z-10 overflow-hidden lg:left-72">
          <div className="absolute -top-28 -right-24 h-96 w-96 rounded-full bg-brand-100/60 blur-3xl" />
          <div className="absolute top-1/2 -left-24 h-80 w-80 rounded-full bg-sky-100/70 blur-3xl" />
          <div className="absolute right-1/4 -bottom-28 h-80 w-80 rounded-full bg-accent-100/50 blur-3xl" />
        </div>
        <main className="mx-auto w-full max-w-6xl px-4 py-7 sm:px-6 lg:px-10 lg:py-10">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
