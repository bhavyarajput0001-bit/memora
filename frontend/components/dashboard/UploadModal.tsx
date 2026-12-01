"use client";

import { useState, useRef, useEffect } from "react";
import { X, Upload, FileText, Image, Mail, Calendar as CalendarIcon, FileText as NotesFile, Loader2, CheckCircle, AlertCircle } from "lucide-react";
import { motion, AnimatePresence } from "framer-motion";
import { api } from "@/lib/api";

type UploadType = "pdf" | "screenshot" | "email" | "calendar" | "notes";

interface UploadProps {
  isOpen: boolean;
  type: UploadType | null;
  onClose: () => void;
  onUploadComplete: () => void;
}

interface UploadState {
  files: File[];
  uploading: boolean;
  uploaded: boolean;
  error: string | null;
  progress: Record<number, string>;
  summary: string | null;
}

const STATUS_TEXT: Record<string, string> = {
  uploading: "Uploading…",
  queued: "Queued",
  processing: "Extracting & indexing…",
  done: "Added to memory",
  duplicate: "Already in memory",
  failed: "Failed",
};

const UPLOAD_CONFIG: Record<UploadType, { title: string; description: string; accepted: string; icon: any }> = {
  pdf: { title: "Upload documents", description: "PDF, text, Markdown, CSV, JSON, email (.eml) or HTML", accepted: ".pdf,.txt,.md,.csv,.json,.eml,.html", icon: FileText },
  screenshot: { title: "Upload screenshots", description: "PNG or JPEG images (text is read with OCR when available)", accepted: ".png,.jpg,.jpeg", icon: Image },
  email: { title: "Sync Gmail", description: "Import recent emails over IMAP", accepted: "", icon: Mail },
  calendar: { title: "Sync Apple Calendar", description: "Import events from Calendar on the Mac running MEMORA", accepted: "", icon: CalendarIcon },
  notes: { title: "Sync Apple Notes", description: "Import notes from Notes on the Mac running MEMORA", accepted: "", icon: NotesFile },
};

export default function UploadModal({ isOpen, type, onClose, onUploadComplete }: UploadProps) {
  const empty: UploadState = { files: [], uploading: false, uploaded: false, error: null, progress: {}, summary: null };
  const [state, setState] = useState<UploadState>(empty);
  const [email, setEmail] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [connected, setConnected] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (isOpen) {
      setState(empty);
      setEmail("");
      setApiKey("");
      setConnected(false);
    }
  }, [isOpen, type]);

  const handleFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || []);
    setState(prev => ({ ...prev, files }));
  };

  const setProgress = (i: number, status: string) =>
    setState(prev => ({ ...prev, progress: { ...prev.progress, [i]: status } }));

  const finish = (failures: string[], summary: string) => {
    if (failures.length === 0) {
      setState(prev => ({ ...prev, uploading: false, uploaded: true, summary }));
      onUploadComplete();
      setTimeout(onClose, 1800);
    } else {
      setState(prev => ({ ...prev, uploading: false, error: failures.join("\n"), summary }));
      onUploadComplete();
    }
  };

  const handleUpload = async () => {
    if (state.files.length === 0) return;
    setState(prev => ({ ...prev, uploading: true, error: null, progress: {} }));

    // Upload one at a time (the backend has one ingestion worker), then follow each job to completion.
    const failures: string[] = [];
    let added = 0;
    for (const [i, file] of state.files.entries()) {
      setProgress(i, "uploading");
      const queued = await api.ingestFile(file);
      if (!queued.success) {
        setProgress(i, "failed");
        failures.push(`${file.name}: ${queued.error || "upload failed"}`);
        continue;
      }
      const final = await api.waitForJob(queued.data.job_id, (job) => setProgress(i, job.status));
      const status = final.success ? final.data.status : "failed";
      setProgress(i, status);
      if (status === "failed") failures.push(`${file.name}: ${final.data?.error || final.error || "ingestion failed"}`);
      if (status === "done") added += 1;
    }
    finish(failures, `${added} added, ${state.files.length - added - failures.length} already in memory`);
  };

  const handleConnect = async () => {
    if (!type) return;
    setState(prev => ({ ...prev, uploading: true, error: null }));
    const body =
      type === "email"
        ? { gmail: { email: email.trim(), app_password: apiKey.replace(/\s+/g, ""), limit: 50 } }
        : type === "calendar"
          ? { calendar: {} }
          : { notes: {} };
    const res = await api.syncConnectors(body);
    setApiKey("");
    if (!res.success) {
      setState(prev => ({ ...prev, uploading: false, error: res.error || "Sync failed" }));
      return;
    }
    const source = Object.values(res.data.connector_results || {})[0];
    if (source?.status === "error") {
      setState(prev => ({ ...prev, uploading: false, error: "Couldn't read from this source. Check the credentials or macOS permissions on the machine running MEMORA." }));
      return;
    }
    setConnected(true);
    finish(res.data.errors || [], `${res.data.queued} queued for import, ${res.data.duplicates} already in memory`);
  };

  const config = type ? UPLOAD_CONFIG[type] : null;
  const Icon = config?.icon || Upload;

  return (
    <AnimatePresence>
      {isOpen && type && (
        <>
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={onClose}
            className="fixed inset-0 bg-black/70 backdrop-blur-md z-[60]"
          />
          
          <motion.div
            initial={{ opacity: 0, scale: 0.9, y: 20 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.9, y: 20 }}
            transition={{ type: "spring", stiffness: 300, damping: 30 }}
            className="fixed glass-card modal z-[70]"
            style={{ top: '50%', left: '50%', transform: 'translate(-50%, -50%)', width: 'min(90vw, 28rem)' }}
          >
            {/* Header */}
            <div className="flex items-center justify-between p-5 border-b border-white/5">
              <div className="flex items-center gap-3">
                <div className="w-10 h-10 rounded-xl bg-cyan-500/15 border border-cyan-500/20 flex items-center justify-center">
                  <Icon size={20} className="text-cyan-400" />
                </div>
                <div>
                  <h2 className="font-semibold text-white text-lg">{config?.title}</h2>
                  <p className="text-xs text-slate-300">{config?.description}</p>
                </div>
              </div>
              <button onClick={onClose} className="p-2 hover:bg-white/10 rounded-xl transition-all">
                <X size={18} className="text-slate-400" />
              </button>
            </div>

            {/* Content */}
            <div className="p-6">
              {type === "pdf" || type === "screenshot" ? (
                /* File Upload View */
                <div className="space-y-4">
                  {!state.uploaded ? (
                    <>
                      <div
                        onClick={() => fileInputRef.current?.click()}
                        className="border-2 border-dashed border-white/10 rounded-2xl p-8 text-center cursor-pointer hover:border-cyan-500/50 hover:bg-cyan-500/5 transition-all group"
                      >
                        <div className="w-16 h-16 rounded-2xl bg-white/5 border border-white/10 flex items-center justify-center mx-auto mb-4 group-hover:scale-110 transition-transform">
                          <Upload size={28} className="text-slate-400 group-hover:text-cyan-400 transition-colors" />
                        </div>
                        <p className="text-slate-300 font-medium mb-1">
                          {state.files.length > 0 
                            ? `${state.files.length} file${state.files.length > 1 ? 's' : ''} selected`
                            : "Click to upload"
                          }
                        </p>
                        <p className="text-xs text-slate-300">Up to 50MB per file</p>
                        <input
                          ref={fileInputRef}
                          type="file"
                          accept={config?.accepted}
                          multiple
                          onChange={handleFileSelect}
                          className="hidden"
                        />
                      </div>

                      {state.files.length > 0 && (
                        <div className="space-y-2">
                          {state.files.map((file, i) => (
                            <div key={i} className="flex items-center gap-3 p-3 bg-white/5 rounded-xl border border-white/5">
                              <div className="w-8 h-8 rounded-lg bg-cyan-500/15 border border-cyan-500/20 flex items-center justify-center">
                                <Icon size={14} className="text-cyan-400" />
                              </div>
                              <div className="flex-1 min-w-0">
                                <p className="text-sm text-slate-200 truncate">{file.name}</p>
                                <p className={`text-xs ${state.progress[i] === "failed" ? "text-rose-400" : state.progress[i] === "done" ? "text-emerald-400" : "text-slate-300"}`}>
                                  {(file.size / 1024 / 1024).toFixed(2)} MB{state.progress[i] ? ` · ${STATUS_TEXT[state.progress[i]] || state.progress[i]}` : ""}
                                </p>
                              </div>
                              <button
                                disabled={state.uploading}
                                onClick={() => setState(prev => ({
                                  ...prev,
                                  files: prev.files.filter((_, idx) => idx !== i)
                                }))}
                                className="p-1.5 hover:bg-white/10 rounded-lg transition-all"
                              >
                                <X size={14} className="text-slate-300" />
                              </button>
                            </div>
                          ))}
                        </div>
                      )}

                      {state.error && (
                        <div className="flex items-start gap-2 text-rose-400 text-sm bg-rose-500/10 border border-rose-500/20 rounded-xl px-4 py-3 whitespace-pre-line">
                          <AlertCircle size={16} className="flex-shrink-0 mt-0.5" />
                          {state.error}
                        </div>
                      )}

                      <button
                        onClick={handleUpload}
                        disabled={state.files.length === 0 || state.uploading}
                        className="w-full px-4 py-3 bg-cyan-500/15 border border-cyan-500/20 text-cyan-400 rounded-xl font-medium hover:bg-cyan-500/25 transition-all disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-2"
                      >
                        {state.uploading ? (
                          <>
                            <Loader2 size={16} className="animate-spin" />
                            Uploading...
                          </>
                        ) : (
                          <>
                            <Upload size={16} />
                            Upload {state.files.length > 0 ? `${state.files.length} files` : ""}
                          </>
                        )}
                      </button>
                    </>
                  ) : (
                    <div className="text-center py-8">
                      <div className="w-16 h-16 rounded-2xl bg-emerald-500/15 border border-emerald-500/20 flex items-center justify-center mx-auto mb-4">
                        <CheckCircle size={32} className="text-emerald-400" />
                      </div>
                      <p className="text-slate-200 font-medium mb-1">Upload complete</p>
                      <p className="text-sm text-slate-300">{state.summary}</p>
                    </div>
                  )}
                </div>
              ) : (
                /* Connection View for Email/Calendar/Notes */
                <div className="space-y-4">
                  {!connected ? (
                    <>
                      <div className="p-4 bg-white/5 rounded-xl border border-white/10">
                        {type === "email" ? (
                          <div className="space-y-3">
                            <input
                              type="email"
                              value={email}
                              onChange={(e) => setEmail(e.target.value)}
                              placeholder="you@gmail.com"
                              autoComplete="off"
                              className="w-full px-4 py-2.5 bg-[#0a0f1e]/60 border border-white/10 rounded-xl text-sm text-slate-200 placeholder-slate-500 outline-none focus:border-cyan-500/50 transition-colors"
                            />
                            <input
                              type="password"
                              value={apiKey}
                              onChange={(e) => setApiKey(e.target.value)}
                              placeholder="Gmail app password (16 characters)"
                              autoComplete="off"
                              className="w-full px-4 py-2.5 bg-[#0a0f1e]/60 border border-white/10 rounded-xl text-sm text-slate-200 placeholder-slate-500 outline-none focus:border-cyan-500/50 transition-colors"
                            />
                            <p className="text-xs text-slate-300">
                              Create one at Google Account → Security → App passwords (requires 2-Step Verification).
                              It is used for this sync only and is not stored.
                            </p>
                          </div>
                        ) : (
                          <p className="text-sm text-slate-300">
                            Reads {type === "calendar" ? "events from Calendar" : "notes from Notes"} on the Mac where the MEMORA
                            backend runs. macOS will ask that machine for permission the first time. This doesn&apos;t work on a
                            cloud-hosted backend.
                          </p>
                        )}
                      </div>

                      {state.error && (
                        <div className="flex items-center gap-2 text-rose-400 text-sm bg-rose-500/10 border border-rose-500/20 rounded-xl px-4 py-3">
                          <AlertCircle size={16} />
                          {state.error}
                        </div>
                      )}

                      <button
                        onClick={handleConnect}
                        disabled={state.uploading || (type === "email" && (!email.trim() || !apiKey.trim()))}
                        className="w-full px-4 py-3 bg-cyan-500/15 border border-cyan-500/20 text-cyan-400 rounded-xl font-medium hover:bg-cyan-500/25 transition-all disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-2"
                      >
                        {state.uploading ? (
                          <>
                            <Loader2 size={16} className="animate-spin" />
                            Syncing…
                          </>
                        ) : (
                          <>
                            <CheckCircle size={16} />
                            Sync now
                          </>
                        )}
                      </button>

                    </>
                  ) : (
                    <div className="text-center py-8">
                      <div className="w-16 h-16 rounded-2xl bg-emerald-500/15 border border-emerald-500/20 flex items-center justify-center mx-auto mb-4">
                        <CheckCircle size={32} className="text-emerald-400" />
                      </div>
                      <p className="text-slate-200 font-medium mb-1">Sync started</p>
                      <p className="text-sm text-slate-300">{state.summary}</p>
                    </div>
                  )}
                </div>
              )}
            </div>
          </motion.div>
        </>
      )}
    </AnimatePresence>
  );
}