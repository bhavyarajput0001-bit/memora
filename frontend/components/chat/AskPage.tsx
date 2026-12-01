"use client";

import { useEffect, useRef, useState } from "react";
import { AlertTriangle, CheckCircle, FileText, HelpCircle, Loader2, Send, Sparkles, XCircle } from "lucide-react";
import { motion } from "framer-motion";
import { api, type Conflict, type QueryResult, type QuerySource } from "@/lib/api";

interface Message {
  id: string;
  role: "user" | "assistant";
  content: string;
  result?: QueryResult;
  error?: string;
}

interface HistoryItem {
  id: string;
  query: string;
  at: number;
}

const HISTORY_KEY = "memora.ask.history";
const HISTORY_LIMIT = 20;

const STATUS_LABEL: Record<string, { label: string; tone: string }> = {
  answered: { label: "GROUNDED ANSWER", tone: "text-emerald-400" },
  conflicting: { label: "SOURCES DISAGREE", tone: "text-amber-400" },
  extractive: { label: "AI OFFLINE · FROM SOURCES", tone: "text-sky-400" },
  insufficient_evidence: { label: "NOT ENOUGH EVIDENCE", tone: "text-slate-400" },
};

function timeAgo(ts: number): string {
  const mins = Math.round((Date.now() - ts) / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.round(mins / 60);
  return hours < 24 ? `${hours}h ago` : `${Math.round(hours / 24)}d ago`;
}

function loadHistory(): HistoryItem[] {
  try {
    return JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]");
  } catch {
    return [];
  }
}

function ConflictCard({ conflict }: { conflict: Conflict }) {
  return (
    <div className="text-sm">
      <div className="text-xs text-slate-300 mb-1.5">
        {conflict.subject} · {conflict.predicate?.replace(/_/g, " ")}
      </div>
      {[conflict.fact_a, conflict.fact_b].map((side, i) => (
        <div key={i} className="flex items-center gap-2 mb-1">
          <span
            className={`px-2.5 py-1 rounded-lg text-xs font-medium border ${
              i === 0 ? "bg-rose-500/10 text-rose-400 border-rose-500/20" : "bg-emerald-500/10 text-emerald-400 border-emerald-500/20"
            }`}
          >
            {side?.value}
          </span>
          <span className="text-slate-300 text-xs">
            {side?.source}
            {side?.date ? ` — ${side.date}` : ""}
          </span>
        </div>
      ))}
      {conflict.explanation && <div className="text-xs text-slate-300 mt-2">{conflict.explanation}</div>}
    </div>
  );
}

function SourceCard({ source }: { source: QuerySource }) {
  return (
    <div className="flex items-start gap-3 p-3 glass-card">
      <FileText size={16} className="text-cyan-500 flex-shrink-0 mt-0.5" />
      <div className="flex-1 min-w-0">
        <div className="text-sm text-slate-200 font-medium">
          <span className="text-cyan-400 mr-1.5">[{source.tag}]</span>
          {source.filename}
        </div>
        {source.page ? <div className="text-xs text-slate-300">Page {source.page}</div> : null}
        <div className="text-xs text-slate-400 mt-1 line-clamp-3">&ldquo;{source.snippet}&rdquo;</div>
      </div>
    </div>
  );
}

export default function AskPage() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [input, setInput] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setHistory(loadHistory());
    const initial = new URLSearchParams(window.location.search).get("q");
    if (initial) void ask(initial);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, isLoading]);

  const remember = (query: string) => {
    const next = [{ id: `${Date.now()}`, query, at: Date.now() }, ...loadHistory().filter((h) => h.query !== query)].slice(
      0,
      HISTORY_LIMIT,
    );
    setHistory(next);
    try {
      localStorage.setItem(HISTORY_KEY, JSON.stringify(next));
    } catch {
      /* storage full or disabled: history is a convenience only */
    }
  };

  async function ask(raw: string) {
    const query = raw.trim();
    if (!query || isLoading) return;
    setMessages((prev) => [...prev, { id: `user-${Date.now()}`, role: "user", content: query }]);
    setInput("");
    setIsLoading(true);
    remember(query);
    const res = await api.query(query);
    setMessages((prev) => [
      ...prev,
      res.success
        ? { id: res.data.request_id, role: "assistant", content: res.data.answer, result: res.data }
        : { id: `err-${Date.now()}`, role: "assistant", content: "", error: res.error || "Something went wrong" },
    ]);
    setIsLoading(false);
  }

  const latest = [...messages].reverse().find((m) => m.result)?.result;

  return (
    <div className="flex h-full gap-6">
      {/* Left: recent questions */}
      <div className="w-64 flex-shrink-0 flex flex-col">
        <h2 className="font-semibold text-white mb-4">Recent questions</h2>
        <div className="flex-1 overflow-y-auto space-y-1">
          {history.length === 0 && <div className="text-xs text-slate-400 px-3">Questions you ask appear here.</div>}
          {history.map((item) => (
            <button
              key={item.id}
              onClick={() => ask(item.query)}
              disabled={isLoading}
              className="w-full text-left px-3 py-3 rounded-xl text-sm transition-all duration-200 text-slate-400 hover:text-slate-200 hover:bg-[#111827] disabled:opacity-50"
            >
              <div className="truncate font-medium">{item.query}</div>
              <div className="text-xs mt-1 opacity-60">{timeAgo(item.at)}</div>
            </button>
          ))}
        </div>
      </div>

      {/* Center: conversation */}
      <div className="flex-1 flex flex-col min-w-0">
        <div className="flex-1 overflow-y-auto space-y-6">
          {messages.length === 0 && !isLoading && (
            <div className="h-full flex flex-col items-center justify-center text-center text-slate-400 gap-3">
              <Sparkles className="text-cyan-500" />
              <div className="text-slate-200 font-medium">Ask anything your memory contains</div>
              <div className="text-sm max-w-md">
                Answers are built only from documents you&apos;ve uploaded, with every claim linked to its source.
              </div>
            </div>
          )}
          {messages.map((msg) => (
            <motion.div key={msg.id} initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} className="space-y-4">
              {msg.role === "user" ? (
                <div className="flex justify-end">
                  <div className="max-w-2xl px-5 py-3.5 bg-gradient-to-r from-cyan-500/20 to-cyan-600/20 border border-cyan-500/30 rounded-2xl text-white">
                    {msg.content}
                  </div>
                </div>
              ) : msg.error ? (
                <div className="flex items-start gap-2 max-w-3xl p-4 rounded-xl bg-rose-500/10 border border-rose-500/30 text-rose-300 text-sm">
                  <XCircle size={16} className="mt-0.5 flex-shrink-0" />
                  <span>{msg.error}</span>
                </div>
              ) : (
                <div className="space-y-4 max-w-3xl">
                  <div>
                    <div className="flex items-center gap-2 mb-3">
                      <div className="w-6 h-6 rounded-full bg-gradient-to-br from-cyan-400 to-cyan-600 flex items-center justify-center">
                        <Sparkles size={12} className="text-white" />
                      </div>
                      <span className="text-xs font-medium text-cyan-400 uppercase tracking-wider">MEMORA</span>
                      {msg.result?.status === "insufficient_evidence" ? (
                        <HelpCircle size={14} className="text-slate-400" />
                      ) : msg.result?.status === "conflicting" ? (
                        <AlertTriangle size={14} className="text-amber-400" />
                      ) : (
                        <CheckCircle size={14} className="text-emerald-500" />
                      )}
                      <span className={`text-xs ${STATUS_LABEL[msg.result?.status || ""]?.tone || "text-slate-300"}`}>
                        {STATUS_LABEL[msg.result?.status || ""]?.label || msg.result?.status}
                      </span>
                      {msg.result && msg.result.confidence > 0 && (
                        <span className="text-xs text-slate-300">{Math.round(msg.result.confidence * 100)}% confidence</span>
                      )}
                    </div>
                    <p className="text-slate-200 text-lg leading-relaxed whitespace-pre-line">{msg.content}</p>
                  </div>

                  {msg.result && msg.result.conflicts.length > 0 && (
                    <div className="bg-amber-500/10 border border-amber-500/30 rounded-xl p-4">
                      <div className="flex items-center gap-2 mb-3">
                        <AlertTriangle size={16} className="text-amber-500" />
                        <span className="text-sm font-semibold text-amber-500">CONFLICT DETECTED</span>
                      </div>
                      <div className="space-y-3">
                        {msg.result.conflicts.map((c) => (
                          <ConflictCard key={c.id} conflict={c} />
                        ))}
                      </div>
                    </div>
                  )}

                  {msg.result && msg.result.sources.length > 0 && (
                    <div>
                      <div className="text-xs text-slate-300 mb-2 uppercase tracking-wider">
                        Sources ({msg.result.sources.length}) · {Math.round(msg.result.retrieval_duration_ms)}ms
                        {msg.result.cached ? " · cached" : ""}
                      </div>
                      <div className="space-y-2">
                        {msg.result.sources.slice(0, 3).map((s) => (
                          <SourceCard key={s.chunk_id} source={s} />
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </motion.div>
          ))}
          {isLoading && (
            <div className="flex items-center gap-2 text-slate-300">
              <Loader2 size={16} className="animate-spin" />
              <span className="text-sm">Searching your memory…</span>
            </div>
          )}
          <div ref={messagesEndRef} />
        </div>

        <div className="pt-4 border-t border-white/5">
          <form
            className="flex gap-3"
            onSubmit={(e) => {
              e.preventDefault();
              void ask(input);
            }}
          >
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder={messages.length ? "Ask a follow-up question…" : "e.g. When is the Atlas demo?"}
              maxLength={5000}
              className="flex-1 px-4 py-3 bg-[#111827]/60 border border-white/5 rounded-xl text-sm text-slate-200 placeholder-slate-500 focus:outline-none focus:border-cyan-500/50 focus:ring-2 focus:ring-cyan-500/20 transition-all"
            />
            <button
              type="submit"
              disabled={isLoading || !input.trim()}
              aria-label="Ask"
              className="px-4 py-3 bg-gradient-to-r from-cyan-500 to-cyan-600 hover:from-cyan-600 hover:to-cyan-700 disabled:from-slate-700 disabled:to-slate-700 disabled:cursor-not-allowed text-white rounded-xl transition-all duration-200 shadow-lg shadow-cyan-500/20 hover:shadow-cyan-500/40"
            >
              <Send size={18} />
            </button>
          </form>
        </div>
      </div>

      {/* Right: evidence for the latest answer */}
      <div className="w-80 flex-shrink-0 hidden xl:block">
        <div className="glass-card p-5 h-full overflow-y-auto">
          <h3 className="font-semibold text-white mb-4 flex items-center gap-2">
            <FileText size={16} className="text-cyan-500" />
            Source Evidence
          </h3>
          {!latest || latest.sources.length === 0 ? (
            <div className="text-xs text-slate-400">The passages behind each answer appear here.</div>
          ) : (
            <div className="space-y-3">
              {latest.sources.map((s) => (
                <div key={s.chunk_id} className="p-3 bg-[#0a0f1e]/60 border border-white/5 rounded-lg">
                  <div className="flex items-center gap-2 mb-2">
                    <FileText size={14} className="text-cyan-500" />
                    <span className="text-sm text-slate-200 font-medium">
                      <span className="text-cyan-400 mr-1">[{s.tag}]</span>
                      {s.filename}
                    </span>
                  </div>
                  {s.page ? <div className="text-xs text-slate-300 mb-2">Page {s.page}</div> : null}
                  <div className="text-xs text-slate-400">&ldquo;{s.snippet}&rdquo;</div>
                </div>
              ))}
              {latest.facts.length > 0 && (
                <div className="pt-2">
                  <div className="text-xs text-slate-300 uppercase tracking-wider mb-2">Facts used</div>
                  {latest.facts.map((f) => (
                    <div key={f.id} className="text-xs text-slate-300 py-1 border-b border-white/5">
                      {f.subject} <span className="text-slate-500">{f.predicate.replace(/_/g, " ")}</span> {f.object}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
