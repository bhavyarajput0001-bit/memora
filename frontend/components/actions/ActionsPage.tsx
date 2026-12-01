"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { AlertCircle, Bell, CheckCircle, Clock, FileText, Loader2, Mail, RefreshCw, Scale, XCircle } from "lucide-react";
import { motion } from "framer-motion";
import { api, type MemoryAction } from "@/lib/api";

type Tab = "suggested" | "approved" | "completed";

const TAB_STATUS: Record<Tab, string> = {
  suggested: "proposed",
  approved: "approved",
  completed: "executed,rejected,failed",
};

const TYPE_ICON: Record<MemoryAction["type"], typeof Bell> = {
  create_reminder: Bell,
  create_task: Clock,
  draft_email: Mail,
  generate_summary: FileText,
  review_conflict: Scale,
};

const STATUS_STYLE: Record<MemoryAction["status"], string> = {
  proposed: "bg-amber-500/10 text-amber-400",
  approved: "bg-cyan-500/10 text-cyan-400",
  executed: "bg-emerald-500/10 text-emerald-400",
  rejected: "bg-slate-500/10 text-slate-400",
  failed: "bg-rose-500/10 text-rose-400",
};

function formatWhen(iso?: string | null): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

function ResultLine({ action }: { action: MemoryAction }) {
  const r = action.result;
  if (!r) return null;
  if (r.error) return <div className="text-xs text-rose-400 mt-2">Failed: {String(r.error)}</div>;
  if (r.type === "event") return <div className="text-xs text-emerald-400 mt-2">Added to your timeline for {r.date}</div>;
  if (r.type === "summary") return <div className="text-sm text-slate-300 mt-2 whitespace-pre-line">{r.content}</div>;
  if (r.type === "email_draft") return <div className="text-xs text-slate-300 mt-2">Draft prepared (not sent)</div>;
  if (r.type === "review")
    return (
      <Link href="/conflicts" className="text-xs text-cyan-400 hover:text-cyan-300 mt-2 inline-block">
        Open Conflicts →
      </Link>
    );
  return null;
}

export default function ActionsPage() {
  const [tab, setTab] = useState<Tab>("suggested");
  const [actions, setActions] = useState<MemoryAction[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (which: Tab) => {
    setLoading(true);
    const res = await api.getActions(TAB_STATUS[which]);
    if (res.success) {
      setActions(res.data.actions);
      setError(null);
    } else {
      setError(res.error || "Couldn't load actions");
    }
    setLoading(false);
  }, []);

  const refreshSuggestions = useCallback(async () => {
    setBusy("suggest");
    const res = await api.suggestActions();
    if (!res.success) setError(res.error || "Couldn't generate suggestions");
    setBusy(null);
    await load("suggested");
  }, [load]);

  useEffect(() => {
    // Generate fresh suggestions from memory on first visit, then list them.
    void refreshSuggestions();
  }, [refreshSuggestions]);

  const switchTab = (next: Tab) => {
    setTab(next);
    setSelected(null);
    void load(next);
  };

  const act = async (id: string, fn: (id: string) => Promise<{ success: boolean; error?: string }>) => {
    setBusy(id);
    const res = await fn(id);
    if (!res.success) setError(res.error || "Action failed");
    setBusy(null);
    setSelected(null);
    await load(tab);
  };

  return (
    <div className="max-w-3xl mx-auto space-y-6">
      <div className="flex items-end justify-between">
        <div>
          <h1 className="text-2xl font-bold text-white mb-1">Actions</h1>
          <p className="text-slate-400">Suggestions from your memory. Nothing runs until you approve it.</p>
        </div>
        <button
          onClick={refreshSuggestions}
          disabled={busy === "suggest"}
          className="flex items-center gap-2 px-3 py-2 rounded-lg text-xs font-medium text-cyan-400 bg-cyan-500/10 border border-cyan-500/20 hover:bg-cyan-500/20 disabled:opacity-50"
        >
          <RefreshCw size={14} className={busy === "suggest" ? "animate-spin" : ""} />
          Find suggestions
        </button>
      </div>

      <div className="flex items-center gap-1 p-1 bg-[#111827]/60 rounded-xl w-fit border border-white/5">
        {([
          { key: "suggested", label: "Suggested", icon: AlertCircle },
          { key: "approved", label: "Approved", icon: Clock },
          { key: "completed", label: "Completed", icon: CheckCircle },
        ] as const).map(({ key, label, icon: Icon }) => (
          <button
            key={key}
            onClick={() => switchTab(key)}
            className={`flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-medium transition-all ${
              tab === key ? "bg-cyan-500/15 text-cyan-400" : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <Icon size={14} />
            {label}
          </button>
        ))}
      </div>

      {error && (
        <div className="flex items-center gap-2 text-rose-400 text-sm bg-rose-500/10 border border-rose-500/20 rounded-xl px-4 py-3">
          <XCircle size={16} />
          {error}
        </div>
      )}

      <div className="space-y-3">
        {loading ? (
          <div className="flex items-center gap-2 text-slate-400 text-sm">
            <Loader2 size={16} className="animate-spin" /> Loading…
          </div>
        ) : actions.length === 0 ? (
          <div className="glass-card p-8 text-center text-sm text-slate-400">
            {tab === "suggested"
              ? "No suggestions right now. Upcoming deadlines and conflicting sources show up here."
              : tab === "approved"
                ? "Nothing waiting to run."
                : "No completed actions yet."}
          </div>
        ) : (
          actions.map((action, i) => {
            const Icon = TYPE_ICON[action.type] || AlertCircle;
            const open = selected === action.id;
            return (
              <motion.div
                key={action.id}
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: i * 0.03 }}
                onClick={() => setSelected(open ? null : action.id)}
                className={`glass-card p-5 cursor-pointer transition-all ${open ? "border-cyan-500/30" : ""}`}
              >
                <div className="flex items-start gap-4">
                  <div className={`w-10 h-10 rounded-xl flex items-center justify-center ${STATUS_STYLE[action.status]}`}>
                    <Icon size={20} />
                  </div>
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-2 mb-1">
                      <span className="text-sm font-semibold text-white">{action.title}</span>
                      <span className={`text-xs px-2 py-0.5 rounded-lg ${STATUS_STYLE[action.status]}`}>{action.status}</span>
                    </div>
                    <div className="text-sm text-slate-400 mb-2">{action.description}</div>
                    {action.based_on && <div className="text-xs text-slate-300">Based on: {action.based_on}</div>}
                    {action.evidence && <div className="text-xs text-slate-300 mt-1">Evidence: {action.evidence}</div>}
                    {action.scheduled_for && (
                      <div className="text-xs text-slate-300 mt-1">When: {formatWhen(action.scheduled_for)}</div>
                    )}
                    <ResultLine action={action} />
                  </div>
                </div>
                {open && (action.status === "proposed" || action.status === "approved") && (
                  <motion.div
                    initial={{ opacity: 0, height: 0 }}
                    animate={{ opacity: 1, height: "auto" }}
                    className="mt-4 pt-4 border-t border-white/5 flex gap-3"
                    onClick={(e) => e.stopPropagation()}
                  >
                    {action.status === "proposed" ? (
                      <button
                        disabled={busy === action.id}
                        onClick={() => act(action.id, api.approveAction)}
                        className="px-4 py-2 bg-emerald-500/15 text-emerald-400 rounded-lg text-sm font-medium hover:bg-emerald-500/25 transition-colors border border-emerald-500/20 disabled:opacity-50"
                      >
                        Approve
                      </button>
                    ) : (
                      <button
                        disabled={busy === action.id}
                        onClick={() => act(action.id, api.executeAction)}
                        className="px-4 py-2 bg-cyan-500/15 text-cyan-400 rounded-lg text-sm font-medium hover:bg-cyan-500/25 transition-colors border border-cyan-500/20 disabled:opacity-50"
                      >
                        {busy === action.id ? "Running…" : "Run now"}
                      </button>
                    )}
                    <button
                      disabled={busy === action.id}
                      onClick={() => act(action.id, api.rejectAction)}
                      className="px-4 py-2 bg-[#111827]/60 border border-white/5 text-slate-400 rounded-lg text-sm font-medium hover:text-slate-200 hover:border-white/10 transition-all ml-auto disabled:opacity-50"
                    >
                      Dismiss
                    </button>
                  </motion.div>
                )}
              </motion.div>
            );
          })
        )}
      </div>
    </div>
  );
}
