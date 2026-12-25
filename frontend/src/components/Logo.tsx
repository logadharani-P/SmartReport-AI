import { useId } from "react";

interface LogoProps {
  compact?: boolean;
  light?: boolean;
  className?: string;
}

export function LogoMark({ className = "h-10 w-10" }: { className?: string }) {
  const id = useId().replace(/:/g, "");
  return (
    <svg viewBox="0 0 64 64" fill="none" className={className} aria-hidden="true">
      <defs>
        <linearGradient id={`lg-${id}`} x1="6" y1="4" x2="58" y2="60" gradientUnits="userSpaceOnUse">
          <stop stopColor="#8B5CF6" />
          <stop offset="1" stopColor="#4C1D95" />
        </linearGradient>
      </defs>
      <rect width="64" height="64" rx="17" fill={`url(#lg-${id})`} />
      <path
        d="M21 17h17l7 7v22a3 3 0 0 1-3 3H21a3 3 0 0 1-3-3V20a3 3 0 0 1 3-3Z"
        fill="#fff"
        fillOpacity=".96"
      />
      <path d="M38 17v7h7" fill="#DDD6FE" />
      <path d="M25 34h13M25 40h9" stroke="#6D28D9" strokeWidth="2.6" strokeLinecap="round" />
      <path d="M46 7l2 4.6L52.6 13.6 48 15.6 46 20.2l-2-4.6L39.4 13.6 44 11.6 46 7Z" fill="#FDBA74" />
    </svg>
  );
}

export function Logo({ compact = false, light = false, className = "" }: LogoProps) {
  return (
    <span className={`inline-flex items-center gap-2.5 ${className}`}>
      <LogoMark className="h-10 w-10 shrink-0 drop-shadow-[0_6px_14px_rgba(109,40,217,0.35)]" />
      {!compact && (
        <span className={`text-[1.2rem] leading-none font-extrabold tracking-tight ${light ? "text-white" : "text-ink"}`}>
          SmartReport
          <span
            className={`ml-1.5 inline-flex items-center rounded-lg px-1.5 py-0.5 text-[0.72rem] font-extrabold tracking-wide ${
              light ? "bg-white/15 text-orange-200" : "bg-accent-50 text-accent-600 ring-1 ring-accent-200"
            }`}
          >
            AI
          </span>
        </span>
      )}
    </span>
  );
}
