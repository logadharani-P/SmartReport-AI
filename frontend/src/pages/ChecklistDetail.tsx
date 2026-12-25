import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  ArrowLeft,
  CalendarClock,
  Check,
  ListChecks,
  Pencil,
  Plus,
  Trash2,
} from "lucide-react";
import {
  Alert,
  ConfirmDialog,
  EmptyState,
  Modal,
  PageLoader,
  ProgressBar,
  Spinner,
} from "../components/ui";
import { useToast } from "../context/ToastContext";
import { api, errorMessage } from "../lib/api";
import { formatDate } from "../lib/format";
import type { ChecklistDetail, Task } from "../lib/types";

type TaskFilter = "all" | "pending" | "completed";

export function ChecklistDetailPage() {
  const { checklistId } = useParams();
  const navigate = useNavigate();
  const toast = useToast();
  const id = Number(checklistId);
  const validId = Number.isInteger(id) && id > 0;

  const [detail, setDetail] = useState<ChecklistDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<TaskFilter>("all");

  const [newTitle, setNewTitle] = useState("");
  const [newDescription, setNewDescription] = useState("");
  const [adding, setAdding] = useState(false);
  const [addError, setAddError] = useState<string | null>(null);

  const [busyTaskId, setBusyTaskId] = useState<number | null>(null);

  const [editingTask, setEditingTask] = useState<Task | null>(null);
  const [taskTitle, setTaskTitle] = useState("");
  const [taskDescription, setTaskDescription] = useState("");
  const [taskError, setTaskError] = useState<string | null>(null);
  const [taskSaving, setTaskSaving] = useState(false);
  const [deletingTask, setDeletingTask] = useState<Task | null>(null);
  const [taskDeleteBusy, setTaskDeleteBusy] = useState(false);

  const [editOpen, setEditOpen] = useState(false);
  const [cTitle, setCTitle] = useState("");
  const [cDescription, setCDescription] = useState("");
  const [cError, setCError] = useState<string | null>(null);
  const [cSaving, setCSaving] = useState(false);

  const [deleteChecklistOpen, setDeleteChecklistOpen] = useState(false);
  const [checklistDeleteBusy, setChecklistDeleteBusy] = useState(false);

  const load = useCallback(async () => {
    if (!validId) {
      setLoading(false);
      setError("This checklist link is not valid.");
      return;
    }
    setError(null);
    try {
      const result = await api.get<ChecklistDetail>(`/api/checklists/${id}`);
      setDetail(result);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, [id, validId]);

  useEffect(() => {
    setLoading(true);
    setDetail(null);
    void load();
  }, [load]);

  const tasks = detail?.tasks ?? [];
  const visibleTasks = useMemo(() => {
    if (filter === "pending") return tasks.filter((task) => !task.is_completed);
    if (filter === "completed") return tasks.filter((task) => task.is_completed);
    return tasks;
  }, [filter, tasks]);

  const pendingCount = tasks.filter((task) => !task.is_completed).length;
  const completedCount = tasks.length - pendingCount;

  async function handleAddTask(event: FormEvent) {
    event.preventDefault();
    if (!detail || adding) return;
    const title = newTitle.trim();
    if (!title) {
      setAddError("Please enter a task title.");
      return;
    }
    setAdding(true);
    setAddError(null);
    try {
      const updated = await api.post<ChecklistDetail>(`/api/checklists/${detail.id}/tasks`, {
        title,
        description: newDescription.trim() || null,
      });
      setDetail(updated);
      setNewTitle("");
      setNewDescription("");
    } catch (err) {
      setAddError(errorMessage(err));
    } finally {
      setAdding(false);
    }
  }

  async function toggleTask(task: Task) {
    if (!detail || busyTaskId !== null) return;
    setBusyTaskId(task.id);
    setError(null);
    try {
      const updated = await api.put<ChecklistDetail>(`/api/tasks/${task.id}`, {
        is_completed: !task.is_completed,
      });
      setDetail(updated);
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setBusyTaskId(null);
    }
  }

  function openTaskEdit(task: Task) {
    setEditingTask(task);
    setTaskTitle(task.title);
    setTaskDescription(task.description ?? "");
    setTaskError(null);
  }

  async function handleTaskEdit(event: FormEvent) {
    event.preventDefault();
    if (!editingTask || taskSaving) return;
    if (!taskTitle.trim()) {
      setTaskError("Task title cannot be empty.");
      return;
    }
    setTaskSaving(true);
    setTaskError(null);
    try {
      const updated = await api.patch<ChecklistDetail>(`/api/tasks/${editingTask.id}`, {
        title: taskTitle.trim(),
        description: taskDescription.trim() || null,
      });
      setDetail(updated);
      setEditingTask(null);
      toast.success("Task updated.");
    } catch (err) {
      setTaskError(errorMessage(err));
    } finally {
      setTaskSaving(false);
    }
  }

  async function handleDeleteTask() {
    if (!deletingTask || !detail) return;
    setTaskDeleteBusy(true);
    try {
      await api.delete(`/api/tasks/${deletingTask.id}`);
      setDeletingTask(null);
      await load();
      toast.success("Task deleted.");
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setTaskDeleteBusy(false);
    }
  }

  function openChecklistEdit() {
    if (!detail) return;
    setCTitle(detail.title);
    setCDescription(detail.description ?? "");
    setCError(null);
    setEditOpen(true);
  }

  async function handleChecklistEdit(event: FormEvent) {
    event.preventDefault();
    if (!detail || cSaving) return;
    if (!cTitle.trim()) {
      setCError("Checklist title cannot be empty.");
      return;
    }
    setCSaving(true);
    setCError(null);
    try {
      const updated = await api.put<ChecklistDetail>(`/api/checklists/${detail.id}`, {
        title: cTitle.trim(),
        description: cDescription.trim() || null,
      });
      setDetail(updated);
      setEditOpen(false);
      toast.success("Checklist updated.");
    } catch (err) {
      setCError(errorMessage(err));
    } finally {
      setCSaving(false);
    }
  }

  async function handleDeleteChecklist() {
    if (!detail) return;
    setChecklistDeleteBusy(true);
    try {
      await api.delete(`/api/checklists/${detail.id}`);
      toast.success(`Checklist "${detail.title}" deleted.`);
      navigate("/checklists", { replace: true });
    } catch (err) {
      toast.error(errorMessage(err));
      setDeleteChecklistOpen(false);
    } finally {
      setChecklistDeleteBusy(false);
    }
  }

  if (loading) return <PageLoader label="Loading checklist…" />;

  if (!detail) {
    return (
      <div className="animate-fade-up">
        <div className="card">
          <EmptyState
            icon={<ListChecks className="h-6 w-6" />}
            title="Checklist not found"
            description={error ?? "This checklist may have been deleted or does not belong to your account."}
            action={
              <Link to="/checklists" className="btn btn-primary">
                <ArrowLeft className="h-4 w-4" />
                Back to checklists
              </Link>
            }
            className="py-16"
          />
        </div>
      </div>
    );
  }

  const allDone = detail.task_count > 0 && detail.completed_count === detail.task_count;

  return (
    <div className="animate-fade-up">
      <Link
        to="/checklists"
        className="mb-5 inline-flex items-center gap-1.5 text-sm font-semibold text-slate-500 transition hover:text-brand-700"
      >
        <ArrowLeft className="h-4 w-4" />
        All checklists
      </Link>

      {error && (
        <div className="mb-5">
          <Alert kind="error">{error}</Alert>
        </div>
      )}

      {/* Header card */}
      <section className="card p-5 sm:p-6">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-2xl font-extrabold tracking-tight text-ink break-words">{detail.title}</h1>
              {allDone && <span className="badge badge-green">All done</span>}
            </div>
            {detail.description && (
              <p className="mt-2 max-w-2xl text-sm leading-relaxed text-slate-600 whitespace-pre-line">{detail.description}</p>
            )}
            <p className="mt-3 inline-flex items-center gap-1.5 text-xs text-slate-500">
              <CalendarClock className="h-3.5 w-3.5" />
              Created {formatDate(detail.created_at)} · Updated {formatDate(detail.updated_at)}
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <button type="button" className="btn btn-secondary btn-sm" onClick={openChecklistEdit}>
              <Pencil className="h-3.5 w-3.5" />
              Edit
            </button>
            <button
              type="button"
              className="btn btn-danger btn-sm"
              onClick={() => setDeleteChecklistOpen(true)}
            >
              <Trash2 className="h-3.5 w-3.5" />
              Delete
            </button>
          </div>
        </div>

        <div className="mt-6 rounded-2xl border border-slate-200 bg-slate-50/70 p-4">
          <div className="mb-2 flex items-center justify-between text-sm">
            <span className="font-bold text-ink">
              {detail.completed_count} of {detail.task_count} tasks completed
            </span>
            <span className={`font-extrabold ${allDone ? "text-mint-700" : "text-brand-700"}`}>{detail.progress}%</span>
          </div>
          <ProgressBar value={detail.progress} tone={allDone ? "mint" : detail.progress >= 50 ? "brand" : "accent"} />
        </div>
      </section>

      <div className="mt-5 grid gap-5 lg:grid-cols-[1fr_20rem]">
        {/* Task list */}
        <section className="card overflow-hidden" aria-label="Tasks">
          <div className="flex flex-col gap-3 border-b border-slate-100 px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
            <h2 className="text-base font-bold text-ink">Tasks</h2>
            <div className="inline-flex w-fit rounded-xl bg-slate-100 p-1" role="tablist" aria-label="Filter tasks">
              {(
                [
                  { key: "all", label: `All (${tasks.length})` },
                  { key: "pending", label: `Pending (${pendingCount})` },
                  { key: "completed", label: `Done (${completedCount})` },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.key}
                  type="button"
                  role="tab"
                  aria-selected={filter === tab.key}
                  onClick={() => setFilter(tab.key)}
                  className={`cursor-pointer rounded-lg px-3 py-1.5 text-xs font-bold transition ${
                    filter === tab.key ? "bg-white text-brand-700 shadow-sm" : "text-slate-500 hover:text-slate-800"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          </div>

          {tasks.length === 0 ? (
            <EmptyState
              icon={<ListChecks className="h-6 w-6" />}
              title="No tasks yet"
              description="Add your first task using the form. Tick tasks off to update the checklist progress."
              className="py-12"
            />
          ) : visibleTasks.length === 0 ? (
            <EmptyState
              icon={<Check className="h-6 w-6" />}
              title={filter === "pending" ? "No pending tasks" : "No completed tasks yet"}
              description={
                filter === "pending"
                  ? "Everything on this checklist is done. Great work!"
                  : "Tick a task to mark it complete — it will appear here."
              }
              action={
                <button type="button" className="btn btn-secondary btn-sm" onClick={() => setFilter("all")}>
                  Show all tasks
                </button>
              }
              className="py-12"
            />
          ) : (
            <ul className="divide-y divide-slate-100">
              {visibleTasks.map((task) => (
                <li
                  key={task.id}
                  className={`flex items-start gap-3.5 px-5 py-4 transition ${task.is_completed ? "bg-mint-50/30" : "hover:bg-slate-50/60"}`}
                >
                  <button
                    type="button"
                    role="checkbox"
                    aria-checked={task.is_completed}
                    aria-label={`Mark "${task.title}" as ${task.is_completed ? "pending" : "completed"}`}
                    onClick={() => void toggleTask(task)}
                    disabled={busyTaskId !== null}
                    className={`mt-0.5 flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded-lg border-2 transition focus-visible:ring-4 focus-visible:ring-brand-200 focus-visible:outline-none disabled:cursor-wait ${
                      task.is_completed
                        ? "border-mint-500 bg-mint-500 text-white"
                        : "border-slate-300 bg-white text-transparent hover:border-brand-400 hover:text-brand-200"
                    }`}
                  >
                    {busyTaskId === task.id ? <Spinner className="h-3.5 w-3.5 text-white" /> : <Check className="h-4 w-4" />}
                  </button>
                  <div className="min-w-0 flex-1">
                    <p
                      className={`text-sm font-bold break-words ${
                        task.is_completed ? "text-slate-400 line-through" : "text-ink"
                      }`}
                    >
                      {task.title}
                    </p>
                    {task.description && (
                      <p className="mt-1 text-xs leading-relaxed break-words text-slate-500">{task.description}</p>
                    )}
                  </div>
                  <div className="flex shrink-0 items-center gap-0.5">
                    <button
                      type="button"
                      className="btn-icon h-8 w-8"
                      onClick={() => openTaskEdit(task)}
                      aria-label={`Edit task ${task.title}`}
                      title="Edit task"
                    >
                      <Pencil className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      className="btn-icon h-8 w-8 hover:bg-rose-50 hover:text-rose-600"
                      onClick={() => setDeletingTask(task)}
                      aria-label={`Delete task ${task.title}`}
                      title="Delete task"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        {/* Add task */}
        <aside>
          <form onSubmit={handleAddTask} className="card sticky top-20 space-y-3.5 p-5" noValidate>
            <div>
              <h2 className="text-base font-bold text-ink">Add a task</h2>
              <p className="mt-0.5 text-xs text-slate-500">New tasks start as pending.</p>
            </div>
            {addError && <Alert kind="error">{addError}</Alert>}
            <div>
              <label htmlFor="task-title" className="label">
                Task title
              </label>
              <input
                id="task-title"
                className="input"
                value={newTitle}
                onChange={(event) => setNewTitle(event.target.value)}
                placeholder="e.g. Review final report"
                maxLength={240}
                disabled={adding}
              />
            </div>
            <div>
              <label htmlFor="task-description" className="label">
                Notes <span className="font-normal text-slate-400">(optional)</span>
              </label>
              <textarea
                id="task-description"
                className="input min-h-20 resize-y"
                value={newDescription}
                onChange={(event) => setNewDescription(event.target.value)}
                placeholder="Extra details…"
                maxLength={2000}
                disabled={adding}
              />
            </div>
            <button type="submit" className="btn btn-primary w-full" disabled={adding}>
              {adding ? <Spinner className="h-4 w-4" /> : <Plus className="h-4 w-4" />}
              {adding ? "Adding…" : "Add task"}
            </button>
            {detail.task_count >= 500 && (
              <p className="text-xs text-accent-700">This checklist has reached the maximum of 500 tasks.</p>
            )}
          </form>
        </aside>
      </div>

      {/* Edit task modal */}
      <Modal open={editingTask !== null} onClose={() => (taskSaving ? undefined : setEditingTask(null))} title="Edit task">
        <form onSubmit={handleTaskEdit} className="space-y-4" noValidate>
          {taskError && <Alert kind="error">{taskError}</Alert>}
          <div>
            <label htmlFor="edit-task-title" className="label">
              Title
            </label>
            <input
              id="edit-task-title"
              className="input"
              value={taskTitle}
              onChange={(event) => setTaskTitle(event.target.value)}
              maxLength={240}
              autoFocus
            />
          </div>
          <div>
            <label htmlFor="edit-task-description" className="label">
              Notes <span className="font-normal text-slate-400">(optional)</span>
            </label>
            <textarea
              id="edit-task-description"
              className="input min-h-24 resize-y"
              value={taskDescription}
              onChange={(event) => setTaskDescription(event.target.value)}
              maxLength={2000}
            />
          </div>
          <div className="flex flex-col-reverse gap-2.5 pt-2 sm:flex-row sm:justify-end">
            <button type="button" className="btn btn-secondary" onClick={() => setEditingTask(null)} disabled={taskSaving}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={taskSaving}>
              {taskSaving && <Spinner className="h-4 w-4" />}
              {taskSaving ? "Saving…" : "Save task"}
            </button>
          </div>
        </form>
      </Modal>

      {/* Edit checklist modal */}
      <Modal open={editOpen} onClose={() => (cSaving ? undefined : setEditOpen(false))} title="Edit checklist">
        <form onSubmit={handleChecklistEdit} className="space-y-4" noValidate>
          {cError && <Alert kind="error">{cError}</Alert>}
          <div>
            <label htmlFor="detail-edit-title" className="label">
              Title
            </label>
            <input
              id="detail-edit-title"
              className="input"
              value={cTitle}
              onChange={(event) => setCTitle(event.target.value)}
              maxLength={160}
              autoFocus
            />
          </div>
          <div>
            <label htmlFor="detail-edit-description" className="label">
              Description <span className="font-normal text-slate-400">(optional)</span>
            </label>
            <textarea
              id="detail-edit-description"
              className="input min-h-24 resize-y"
              value={cDescription}
              onChange={(event) => setCDescription(event.target.value)}
              maxLength={2000}
            />
          </div>
          <div className="flex flex-col-reverse gap-2.5 pt-2 sm:flex-row sm:justify-end">
            <button type="button" className="btn btn-secondary" onClick={() => setEditOpen(false)} disabled={cSaving}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={cSaving}>
              {cSaving && <Spinner className="h-4 w-4" />}
              {cSaving ? "Saving…" : "Save changes"}
            </button>
          </div>
        </form>
      </Modal>

      <ConfirmDialog
        open={deletingTask !== null}
        title="Delete task?"
        message={
          <>
            <strong className="text-ink">{deletingTask?.title}</strong> will be permanently removed from this checklist.
          </>
        }
        confirmLabel="Delete task"
        busy={taskDeleteBusy}
        onConfirm={() => void handleDeleteTask()}
        onClose={() => setDeletingTask(null)}
      />

      <ConfirmDialog
        open={deleteChecklistOpen}
        title="Delete checklist?"
        message={
          <>
            <strong className="text-ink">{detail.title}</strong> and all {detail.task_count}{" "}
            {detail.task_count === 1 ? "task" : "tasks"} in it will be permanently deleted. This cannot be undone.
          </>
        }
        confirmLabel="Delete checklist"
        busy={checklistDeleteBusy}
        onConfirm={() => void handleDeleteChecklist()}
        onClose={() => setDeleteChecklistOpen(false)}
      />
    </div>
  );
}
