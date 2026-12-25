import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  ArrowRight,
  CheckCircle2,
  Circle,
  ListChecks,
  Pencil,
  Plus,
  Search,
  Trash2,
} from "lucide-react";
import {
  Alert,
  ConfirmDialog,
  EmptyState,
  Modal,
  PageHeader,
  ProgressBar,
  Spinner,
} from "../components/ui";
import { useToast } from "../context/ToastContext";
import { api, errorMessage } from "../lib/api";
import { formatDate, pluralize } from "../lib/format";
import type { ChecklistDetail, ChecklistList, ChecklistSummary } from "../lib/types";

function progressTone(progress: number): "mint" | "brand" | "accent" {
  if (progress >= 100) return "mint";
  if (progress >= 50) return "brand";
  return "accent";
}

export function ChecklistsPage() {
  const toast = useToast();
  const navigate = useNavigate();

  const [data, setData] = useState<ChecklistList | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");

  const [createOpen, setCreateOpen] = useState(false);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const [editing, setEditing] = useState<ChecklistSummary | null>(null);
  const [editTitle, setEditTitle] = useState("");
  const [editDescription, setEditDescription] = useState("");
  const [editError, setEditError] = useState<string | null>(null);
  const [editSaving, setEditSaving] = useState(false);

  const [deleting, setDeleting] = useState<ChecklistSummary | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);

  const load = useCallback(async () => {
    setError(null);
    setLoading(true);
    try {
      const result = await api.get<ChecklistList>("/api/checklists");
      setData(result);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const filtered = useMemo(() => {
    const items = data?.items ?? [];
    const q = query.trim().toLowerCase();
    if (!q) return items;
    return items.filter(
      (item) =>
        item.title.toLowerCase().includes(q) || (item.description ?? "").toLowerCase().includes(q),
    );
  }, [data, query]);

  function openCreate() {
    setTitle("");
    setDescription("");
    setFormError(null);
    setCreateOpen(true);
  }

  async function handleCreate(event: FormEvent) {
    event.preventDefault();
    if (saving) return;
    if (!title.trim()) {
      setFormError("Please enter a title for your checklist.");
      return;
    }
    setSaving(true);
    setFormError(null);
    try {
      const created = await api.post<ChecklistDetail>("/api/checklists", {
        title: title.trim(),
        description: description.trim() || null,
      });
      toast.success(`Checklist "${created.title}" created.`);
      setCreateOpen(false);
      navigate(`/checklists/${created.id}`);
    } catch (err) {
      setFormError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  function openEdit(checklist: ChecklistSummary) {
    setEditing(checklist);
    setEditTitle(checklist.title);
    setEditDescription(checklist.description ?? "");
    setEditError(null);
  }

  async function handleEdit(event: FormEvent) {
    event.preventDefault();
    if (!editing || editSaving) return;
    if (!editTitle.trim()) {
      setEditError("Checklist title cannot be empty.");
      return;
    }
    setEditSaving(true);
    setEditError(null);
    try {
      const updated = await api.put<ChecklistDetail>(`/api/checklists/${editing.id}`, {
        title: editTitle.trim(),
        description: editDescription.trim() || null,
      });
      toast.success("Checklist updated.");
      setEditing(null);
      setData((current) =>
        current
          ? {
              ...current,
              items: current.items.map((item) =>
                item.id === updated.id
                  ? {
                      id: updated.id,
                      title: updated.title,
                      description: updated.description,
                      task_count: updated.task_count,
                      completed_count: updated.completed_count,
                      progress: updated.progress,
                      created_at: updated.created_at,
                      updated_at: updated.updated_at,
                    }
                  : item,
              ),
            }
          : current,
      );
      void load();
    } catch (err) {
      setEditError(errorMessage(err));
    } finally {
      setEditSaving(false);
    }
  }

  async function handleDelete() {
    if (!deleting) return;
    setDeleteBusy(true);
    try {
      await api.delete(`/api/checklists/${deleting.id}`);
      toast.success(`Checklist "${deleting.title}" deleted.`);
      setDeleting(null);
      setData((current) =>
        current
          ? { items: current.items.filter((item) => item.id !== deleting.id), total: Math.max(0, current.total - 1) }
          : current,
      );
      void load();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setDeleteBusy(false);
    }
  }

  return (
    <div className="animate-fade-up">
      <PageHeader
        eyebrow="Smart Checklist Manager"
        title="Checklists"
        description="Break work into checklists and tasks. Tick tasks off as you go — progress is calculated and saved automatically."
        actions={
          <button type="button" className="btn btn-primary" onClick={openCreate}>
            <Plus className="h-4 w-4" />
            New checklist
          </button>
        }
      />

      {error && (
        <div className="mb-5">
          <Alert kind="error">
            {error}{" "}
            <button type="button" className="font-semibold underline" onClick={() => void load()}>
              Try again
            </button>
          </Alert>
        </div>
      )}

      {data && data.total > 0 && (
        <div className="mb-5 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="relative max-w-sm flex-1">
            <Search className="pointer-events-none absolute top-1/2 left-3.5 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input
              type="search"
              className="input pl-10"
              placeholder="Search checklists…"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              aria-label="Search checklists"
            />
          </div>
          <p className="text-xs font-semibold text-slate-500">
            {pluralize(data.total, "checklist")}
            {query ? ` · ${filtered.length} shown` : ""}
          </p>
        </div>
      )}

      {loading && !data && (
        <div className="flex items-center justify-center gap-2 py-20 text-sm text-slate-500">
          <Spinner className="h-5 w-5 text-brand-600" />
          Loading your checklists…
        </div>
      )}

      {data && data.total === 0 && (
        <div className="card">
          <EmptyState
            icon={<ListChecks className="h-6 w-6" />}
            title="No checklists yet"
            description="Create your first checklist to organise tasks and track progress toward your next goal."
            action={
              <button type="button" className="btn btn-primary" onClick={openCreate}>
                <Plus className="h-4 w-4" />
                Create your first checklist
              </button>
            }
            className="py-16"
          />
        </div>
      )}

      {data && data.total > 0 && filtered.length === 0 && (
        <div className="card">
          <EmptyState
            icon={<Search className="h-6 w-6" />}
            title="No matching checklists"
            description={`Nothing matches "${query.trim()}". Try a different search.`}
            action={
              <button type="button" className="btn btn-secondary" onClick={() => setQuery("")}>
                Clear search
              </button>
            }
          />
        </div>
      )}

      {filtered.length > 0 && (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {filtered.map((checklist) => {
            const complete = checklist.task_count > 0 && checklist.completed_count === checklist.task_count;
            return (
              <div key={checklist.id} className="card card-hover flex flex-col p-5">
                <div className="mb-3 flex items-start justify-between gap-2">
                  <Link to={`/checklists/${checklist.id}`} className="group min-w-0 flex-1">
                    <h2 className="truncate text-base font-bold text-ink transition group-hover:text-brand-700">
                      {checklist.title}
                    </h2>
                    {checklist.description && (
                      <p className="mt-1 line-clamp-2 text-xs leading-relaxed text-slate-500">{checklist.description}</p>
                    )}
                  </Link>
                  <div className="flex shrink-0 items-center gap-0.5">
                    <button
                      type="button"
                      className="btn-icon h-8 w-8"
                      onClick={() => openEdit(checklist)}
                      aria-label={`Edit checklist ${checklist.title}`}
                      title="Edit checklist"
                    >
                      <Pencil className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      className="btn-icon h-8 w-8 hover:bg-rose-50 hover:text-rose-600"
                      onClick={() => setDeleting(checklist)}
                      aria-label={`Delete checklist ${checklist.title}`}
                      title="Delete checklist"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>

                <div className="mt-1 mb-4 flex-1">
                  <div className="mb-2 flex items-center justify-between text-xs font-semibold text-slate-600">
                    <span className="inline-flex items-center gap-1.5">
                      {complete ? (
                        <CheckCircle2 className="h-3.5 w-3.5 text-mint-600" />
                      ) : (
                        <Circle className="h-3.5 w-3.5 text-slate-400" />
                      )}
                      {checklist.completed_count} of {checklist.task_count} tasks done
                    </span>
                    <span className={complete ? "text-mint-700" : "text-brand-700"}>{checklist.progress}%</span>
                  </div>
                  <ProgressBar value={checklist.progress} tone={progressTone(checklist.progress)} />
                </div>

                <div className="flex items-center justify-between border-t border-slate-100 pt-3.5">
                  <span className="text-[11px] text-slate-400">Updated {formatDate(checklist.updated_at)}</span>
                  <Link
                    to={`/checklists/${checklist.id}`}
                    className="inline-flex items-center gap-1 text-xs font-bold text-brand-700 hover:underline"
                  >
                    Open checklist
                    <ArrowRight className="h-3.5 w-3.5" />
                  </Link>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Create modal */}
      <Modal
        open={createOpen}
        onClose={() => (saving ? undefined : setCreateOpen(false))}
        title="New checklist"
        description="Give it a clear title. You can add tasks right after creating it."
      >
        <form onSubmit={handleCreate} className="space-y-4" noValidate>
          {formError && <Alert kind="error">{formError}</Alert>}
          <div>
            <label htmlFor="checklist-title" className="label">
              Title
            </label>
            <input
              id="checklist-title"
              className="input"
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              placeholder="e.g. Product launch plan"
              maxLength={160}
              autoFocus
              required
            />
          </div>
          <div>
            <label htmlFor="checklist-description" className="label">
              Description <span className="font-normal text-slate-400">(optional)</span>
            </label>
            <textarea
              id="checklist-description"
              className="input min-h-24 resize-y"
              value={description}
              onChange={(event) => setDescription(event.target.value)}
              placeholder="What is this checklist for?"
              maxLength={2000}
            />
          </div>
          <div className="flex flex-col-reverse gap-2.5 pt-2 sm:flex-row sm:justify-end">
            <button type="button" className="btn btn-secondary" onClick={() => setCreateOpen(false)} disabled={saving}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={saving}>
              {saving ? <Spinner className="h-4 w-4" /> : <Plus className="h-4 w-4" />}
              {saving ? "Creating…" : "Create checklist"}
            </button>
          </div>
        </form>
      </Modal>

      {/* Edit modal */}
      <Modal
        open={editing !== null}
        onClose={() => (editSaving ? undefined : setEditing(null))}
        title="Edit checklist"
      >
        <form onSubmit={handleEdit} className="space-y-4" noValidate>
          {editError && <Alert kind="error">{editError}</Alert>}
          <div>
            <label htmlFor="edit-title" className="label">
              Title
            </label>
            <input
              id="edit-title"
              className="input"
              value={editTitle}
              onChange={(event) => setEditTitle(event.target.value)}
              maxLength={160}
              autoFocus
              required
            />
          </div>
          <div>
            <label htmlFor="edit-description" className="label">
              Description <span className="font-normal text-slate-400">(optional)</span>
            </label>
            <textarea
              id="edit-description"
              className="input min-h-24 resize-y"
              value={editDescription}
              onChange={(event) => setEditDescription(event.target.value)}
              maxLength={2000}
            />
          </div>
          <div className="flex flex-col-reverse gap-2.5 pt-2 sm:flex-row sm:justify-end">
            <button type="button" className="btn btn-secondary" onClick={() => setEditing(null)} disabled={editSaving}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={editSaving}>
              {editSaving ? <Spinner className="h-4 w-4" /> : null}
              {editSaving ? "Saving…" : "Save changes"}
            </button>
          </div>
        </form>
      </Modal>

      <ConfirmDialog
        open={deleting !== null}
        title="Delete checklist?"
        message={
          <>
            <strong className="text-ink">{deleting?.title}</strong> and all {pluralize(deleting?.task_count ?? 0, "task")}{" "}
            in it will be permanently deleted. This cannot be undone.
          </>
        }
        confirmLabel="Delete checklist"
        busy={deleteBusy}
        onConfirm={() => void handleDelete()}
        onClose={() => setDeleting(null)}
      />
    </div>
  );
}
