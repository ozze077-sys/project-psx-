import { useQuery } from "@tanstack/react-query";
import { Server } from "lucide-react";
import { api } from "../api";
import { Card, Pill } from "./ui";

/** Key rack: one "rack unit" per AI key - status light, today's usage, live limits, 7-day history. */
const LED: Record<string, string> = { ok: "bg-up shadow-[0_0_8px] shadow-up", paused: "bg-warn shadow-[0_0_8px] shadow-warn", error: "bg-down shadow-[0_0_8px] shadow-down", "no-key": "bg-muted/40" };
const LABEL: Record<string, string> = { ok: "working", paused: "paused (limit hit)", error: "error", "no-key": "no key" };
const fmt = (n: number | null | undefined) => (n == null ? "—" : n >= 1000 ? `${(n / 1000).toFixed(n >= 10000 ? 0 : 1)}k` : String(n));

function Bar({ label, used, limit, left, reset }: { label: string; used?: number; limit?: number | null; left?: number | null; reset?: string | null }) {
  if (!limit) return null;
  const u = used ?? (left != null ? limit - left : 0);
  const pct = Math.min(100, Math.max(0, (u / limit) * 100));
  const color = pct > 85 ? "bg-down" : pct > 60 ? "bg-warn" : "bg-up";
  return (
    <div>
      <div className="flex justify-between text-[11px] text-muted">
        <span>{label}</span>
        <span className="num">{fmt(left ?? limit - u)} left of {fmt(limit)}{reset ? ` · resets ${reset}` : ""}</span>
      </div>
      <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-line"><div className={`h-full rounded-full ${color} transition-all`} style={{ width: `${pct}%` }} /></div>
    </div>
  );
}

function Spark({ history }: { history: { day: string; calls: number }[] }) {
  const max = Math.max(1, ...history.map(h => h.calls));
  return (
    <div className="flex h-8 items-end gap-0.5" title="calls per day, last 7 days">
      {history.map(h => (
        <div key={h.day} className="w-2 rounded-sm bg-accent/70" style={{ height: `${Math.max(6, (h.calls / max) * 100)}%`, opacity: h.calls ? 1 : 0.25 }} title={`${h.day}: ${h.calls} calls`} />
      ))}
    </div>
  );
}

export function KeyRack({ compact = false }: { compact?: boolean }) {
  const q = useQuery({ queryKey: ["ai-rack"], queryFn: () => api("/api/ai-rack"), refetchInterval: 15000 });
  const all: any[] = q.data || [];
  const rows = compact ? all.filter(k => k.has_key) : [...all].sort((a, b) => Number(b.has_key) - Number(a.has_key));
  const live = all.filter(k => k.state === "ok").length;
  return (
    <Card title={<span className="flex items-center gap-2"><Server className="h-4 w-4" />AI key rack — usage & limits</span>}
      right={<span className="text-xs text-muted">{live} working · {all.filter(k => k.has_key).length} keys · updates every 15 s</span>}>
      {!compact && <p className="mb-4 text-sm text-muted">Each row is one AI key. Green light = working, yellow = it hit its free limit and is resting, grey = no key added.
        Bars show how much of the free limit is left (only some providers report this live).</p>}
      <div className="space-y-2">
        {rows.map(k => {
          const today = Object.entries(k.models_today || {}) as [string, any][];
          return (
            <div key={k.id} className={`rounded-xl border border-line bg-panel2/60 p-3 ${k.has_key ? "" : "opacity-60"}`}>
              <div className="flex flex-wrap items-center gap-3">
                <span className={`h-2.5 w-2.5 rounded-full ${LED[k.state] || LED["no-key"]}`} />
                <b className="min-w-[150px]">{k.name}</b>
                <span className="text-xs text-muted">{LABEL[k.state] || k.state}{k.paused_min ? ` · back in ${k.paused_min} min` : ""}</span>
                <div className="flex-1" />
                {k.has_key && (
                  <div className="num flex items-center gap-4 text-xs">
                    <span><span className="text-muted">calls </span><b>{k.calls_today}</b></span>
                    <span><span className="text-muted">tokens </span><b>{fmt(k.tokens_today)}</b></span>
                    <span className={k.limit_hits_today ? "text-warn" : ""}><span className="text-muted">limit hits </span><b>{k.limit_hits_today}</b></span>
                    <Spark history={k.history || []} />
                  </div>
                )}
                {!k.has_key && <a href={k.signup} target="_blank" className="text-xs text-accent hover:underline">get free key</a>}
              </div>
              {k.has_key && (
                <div className="mt-2 space-y-2 pl-5">
                  {(k.limits || []).map((l: any) => (
                    <div key={l.model} className="grid gap-2 sm:grid-cols-[180px_1fr_1fr] sm:items-center">
                      <span className="truncate text-[11px] text-muted" title={l.model}>{l.model}</span>
                      <Bar label="requests today" limit={l.req_day_limit} left={l.req_day_left} reset={l.reset_req} />
                      <Bar label="tokens this minute" limit={l.tok_min_limit} left={l.tok_min_left} reset={l.reset_tok} />
                    </div>
                  ))}
                  {!(k.limits || []).length && k.known_limit && <div className="text-[11px] text-muted">{k.known_limit}</div>}
                  {!compact && today.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {today.map(([m, v]) => <Pill key={m} kind={v.limited ? "warn" : "muted"}>{m}: {v.calls} calls</Pill>)}
                    </div>
                  )}
                  {k.last_error && <div className="text-[11px] text-down">last error: {k.last_error}</div>}
                </div>
              )}
            </div>
          );
        })}
        {q.isLoading && <div className="text-sm text-muted">Loading…</div>}
      </div>
    </Card>
  );
}
