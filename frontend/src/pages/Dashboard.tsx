import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  ArrowLeftRight,
  ArrowRight,
  CheckCircle2,
  Clock3,
  FileText,
  HardDrive,
  ListChecks,
  RefreshCw,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { FormatIcon } from "../components/FormatIcon";
import {
  Alert,
  ConvertedBadges,
  EmptyState,
  PageHeader,
  PageLoader,
  ProgressBar,
  Spinner,
  StatusBadge,
} from "../components/ui";
import { useAuth } from "../context/AuthContext";
import { api, errorMessage } from "../lib/api";
import { timeAgo } from "../lib/format";
import type { ActivityItem, DashboardSummary } from "../lib/types";

const MODULES = [
  {
    to: "/converter",
    icon: ArrowLeftRight,
    title: "Universal Converter",
    description: "Convert documents, presentations, spreadsheets and images with real OCR and optional AI grammar correction.",
    accent: "from-brand-500 to-brand-700",
    soft: "bg-brand-50 text-brand-700 ring-brand-100",
    cta: "Open converter",
  },
  {
    to: "/checklists",
    icon: ListChecks,
    title: "Smart Checklists",
    description: "Organise work into checklists, add tasks, tick them off and track live progress saved to your account.",
    accent: "from-mint-400 to-mint-600",
    soft: "bg-mint-50 text-mint-700 ring-mint-100",
    cta: "Manage checklists",
  },
  {
    to: "/storage",
    icon: ShieldCheck,
    title: "Secure Storage",
    description: "Keep private files in an AES-256-GCM encrypted vault with folders, search and authenticated downloads.",
    accent: "from-accent-400 to-accent-600",
    soft: "bg-accent-50 text-accent-700 ring-accent-100",
    cta: "Open secure storage",
  },
] as const;

function StatCard({
  icon: Icon,
  label,
  value,
  tone,
}: {
  icon: typeof FileText;
  label: string;
  value: string | number;
  tone: string;
}) {
  return (
    <div className="card flex items-center gap-3.5 p-4">
      <span className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl ring-1 ring-inset ${tone}`}>
        <Icon className="h-5 w-5" />
      </span>
      <div className="min-w-0">
        <p className="truncate text-xs font-semibold text-slate-500">{label}</p>
        <p className="text-xl font-extrabold tracking-tight text-ink">{value}</p>
      </div>
    </div>
  );
}

function ActivityIcon({ item }: { item: ActivityItem }) {
  if (item.kind === "conversion") {
    return (
      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-brand-50 text-brand-600 ring-1 ring-brand-100 ring-inset">
        <ArrowLeftRight className="h-4 w-4" />
      </span>
    );
  }
  if (item.kind === "checklist") {
    return (
      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-mint-50 text-mint-700 ring-1 ring-mint-100 ring-inset">
        <ListChecks className="h-4 w-4" />
      </span>
    );
  }
  return (
    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-accent-50 text-accent-600 ring-1 ring-accent-100 ring-inset">
      <ShieldCheck className="h-4 w-4" />
    </span>
  );
}

export function DashboardPage() {
  const { user } = useAuth();
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    setError(null);
    try {
      const data = await api.get<DashboardSummary>("/api/dashboard/summary");
      setSummary(data);
    } catch (err) {
      setError(errorMessage(err));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function handleRefresh() {
    setRefreshing(true);
    await load();
    setRefreshing(false);
  }

  if (!summary && !error) return <PageLoader label="Loading your dashboard…" />;

  const stats = summary?.stats;
  const activity = summary?.recent_activity ?? [];
  const documents = summary?.recent_documents ?? [];
  const displayName = (summary?.user ?? user)?.full_name.split(" ")[0] ?? "there";

  return (
    <div className="animate-fade-up">
      <PageHeader
        eyebrow="Dashboard"
        title={`Welcome back, ${displayName}`}
        description="Here is a live snapshot of your conversions, checklists and encrypted storage."
        actions={
          <button type="button" className="btn btn-secondary" onClick={handleRefresh} disabled={refreshing}>
            {refreshing ? <Spinner className="h-4 w-4" /> : <RefreshCw className="h-4 w-4" />}
            Refresh
          </button>
        }
      />

      {error && (
        <div className="mb-6">
          <Alert kind="error">
            {error}{" "}
            <button type="button" className="font-semibold underline" onClick={() => void load()}>
              Try again
            </button>
          </Alert>
        </div>
      )}

      {/* Exactly three primary modules */}
      <section aria-label="Primary modules" className="grid gap-5 lg:grid-cols-3">
        {MODULES.map((module) => (
          <Link key={module.to} to={module.to} className="card card-hover group flex flex-col p-6">
            <div className="mb-5 flex items-start justify-between">
              <span
                className={`inline-flex h-12 w-12 items-center justify-center rounded-2xl bg-linear-to-br text-white shadow-[0_12px_24px_-14px_rgba(76,29,149,0.7)] ${module.accent}`}
              >
                <module.icon className="h-6 w-6" />
              </span>
              <span className={`badge ${module.soft}`}>Module</span>
            </div>
            <h2 className="text-lg font-bold text-ink">{module.title}</h2>
            <p className="mt-2 flex-1 text-sm leading-relaxed text-slate-600">{module.description}</p>
            <span className="mt-5 inline-flex items-center gap-1.5 text-sm font-bold text-brand-700">
              {module.cta}
              <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />
            </span>
          </Link>
        ))}
      </section>

      <section aria-label="Your statistics" className="mt-5 grid gap-3.5 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          icon={CheckCircle2}
          label="Documents converted"
          value={stats?.documents_converted ?? 0}
          tone="bg-mint-50 text-mint-700 ring-mint-100"
        />
        <StatCard
          icon={ListChecks}
          label="Checklists"
          value={stats?.checklists ?? 0}
          tone="bg-brand-50 text-brand-700 ring-brand-100"
        />
        <StatCard
          icon={Clock3}
          label="Tasks pending"
          value={stats?.tasks_pending ?? 0}
          tone="bg-accent-50 text-accent-700 ring-accent-100"
        />
        <StatCard
          icon={HardDrive}
          label="Encrypted files stored"
          value={stats?.stored_files ?? 0}
          tone="bg-sky-50 text-sky-700 ring-sky-100"
        />
      </section>

      {stats && stats.checklists > 0 && (
        <div className="card mt-5 p-5">
          <div className="mb-2.5 flex items-center justify-between gap-3">
            <p className="text-sm font-bold text-ink">Task completion across your checklists</p>
            <p className="text-xs font-semibold text-slate-500">
              {stats.tasks_completed} completed · {stats.tasks_pending} pending
            </p>
          </div>
          <ProgressBar
            tone="mint"
            value={
              stats.tasks_completed + stats.tasks_pending > 0
                ? (stats.tasks_completed / (stats.tasks_completed + stats.tasks_pending)) * 100
                : 0
            }
          />
        </div>
      )}

      <div className="mt-8 grid gap-5 xl:grid-cols-[1.25fr_1fr]">
        <section className="card overflow-hidden" aria-label="Recent activity">
          <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
            <div>
              <h2 className="text-base font-bold text-ink">Recent activity</h2>
              <p className="mt-0.5 text-xs text-slate-500">Your latest conversions, checklist updates and uploads.</p>
            </div>
            <Sparkles className="h-5 w-5 text-accent-500" />
          </div>
          {activity.length === 0 ? (
            <EmptyState
              icon={<Sparkles className="h-6 w-6" />}
              title="Nothing here yet"
              description="Convert a document, create a checklist or store an encrypted file and your activity will appear here."
              action={
                <Link to="/converter" className="btn btn-primary">
                  <ArrowLeftRight className="h-4 w-4" />
                  Start converting
                </Link>
              }
              className="py-14"
            />
          ) : (
            <ul className="divide-y divide-slate-100">
              {activity.map((item) => (
                <li key={item.id} className="flex items-center gap-3.5 px-5 py-3.5 transition hover:bg-slate-50/70">
                  <ActivityIcon item={item} />
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-bold text-ink">{item.title}</p>
                    <p className="truncate text-xs text-slate-500">{item.detail}</p>
                  </div>
                  <div className="flex shrink-0 flex-col items-end gap-1">
                    <span className="text-[11px] font-medium text-slate-400">{timeAgo(item.timestamp)}</span>
                    {item.link && (
                      <Link to={item.link} className="text-xs font-bold text-brand-700 hover:underline">
                        View
                      </Link>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="card overflow-hidden" aria-label="Processed documents">
          <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
            <div>
              <h2 className="text-base font-bold text-ink">Recent documents</h2>
              <p className="mt-0.5 text-xs text-slate-500">Your latest processing jobs and their real status.</p>
            </div>
            <Link to="/converter" className="text-xs font-bold text-brand-700 hover:underline">
              View all
            </Link>
          </div>
          {documents.length === 0 ? (
            <EmptyState
              icon={<FileText className="h-6 w-6" />}
              title="No documents processed yet."
              description="Upload a file in the converter to see it appear here."
              className="py-14"
            />
          ) : (
            <ul className="divide-y divide-slate-100">
              {documents.map((doc) => (
                <li key={doc.id} className="flex items-center gap-3.5 px-5 py-3.5">
                  <FormatIcon format={doc.input_format} size="md" />
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-bold text-ink">{doc.original_filename}</p>
                    <p className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-slate-500">
                      <span>{doc.input_format.toUpperCase()}</span>
                      <ArrowRight className="h-3 w-3" />
                      <span className="font-semibold text-slate-700">{doc.output_format.toUpperCase()}</span>
                      <ConvertedBadges conversion={doc} />
                    </p>
                  </div>
                  <div className="flex shrink-0 flex-col items-end gap-1.5">
                    <StatusBadge status={doc.status} />
                    {doc.download_url && (
                      <button
                        type="button"
                        className="text-xs font-bold text-brand-700 hover:underline"
                        onClick={() => {
                          void api.download(doc.download_url!, doc.output_filename ?? "converted").catch((err) => {
                            setError(errorMessage(err));
                          });
                        }}
                      >
                        Download
                      </button>
                    )}
                    {doc.status === "failed" && doc.error_message && (
                      <span className="max-w-[10rem] truncate text-[11px] text-rose-600" title={doc.error_message}>
                        {doc.error_message}
                      </span>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}
