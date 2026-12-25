import { Link } from "react-router-dom";
import { ArrowLeft, Compass } from "lucide-react";
import { LogoMark } from "../components/Logo";
import { useAuth } from "../context/AuthContext";

export function NotFoundPage() {
  const { user } = useAuth();
  return (
    <div className="relative flex min-h-screen flex-col items-center justify-center overflow-hidden bg-[#faf9ff] px-5 text-center">
      <div className="pointer-events-none absolute inset-0 -z-10">
        <div className="absolute -top-24 -left-24 h-96 w-96 rounded-full bg-brand-200/50 blur-3xl" />
        <div className="absolute -right-24 -bottom-24 h-96 w-96 rounded-full bg-sky-200/50 blur-3xl" />
      </div>
      <LogoMark className="mb-6 h-16 w-16 drop-shadow-[0_12px_24px_rgba(109,40,217,0.35)]" />
      <p className="section-label mb-2">Error 404</p>
      <h1 className="text-3xl font-extrabold tracking-tight text-ink sm:text-4xl">This page could not be found</h1>
      <p className="mt-3 max-w-md text-sm leading-relaxed text-slate-600">
        The page you are looking for does not exist, was moved, or the link is incomplete. Let&apos;s get you back to
        your workspace.
      </p>
      <div className="mt-8 flex flex-col items-center gap-3 sm:flex-row">
        <Link to={user ? "/dashboard" : "/"} className="btn btn-primary">
          <Compass className="h-4 w-4" />
          {user ? "Go to dashboard" : "Back to home"}
        </Link>
        {!user && (
          <Link to="/login" className="btn btn-secondary">
            <ArrowLeft className="h-4 w-4" />
            Log in
          </Link>
        )}
      </div>
    </div>
  );
}
