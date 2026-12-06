import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, ExternalLink, KeyRound, PauseCircle, XCircle } from "lucide-react";
import { api, post } from "../api";
import { Button, Card, Pill, Spinner } from "./ui";

/** Free AI providers pool: add keys (saved as Windows user variables, never in files), test, see usage. */
export function AIProviders() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["ai-pool"], queryFn: () => api("/api/ai-pool"), refetchInterval: 15000 });
  const [keys, setKeys] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<Record<string, { ok: boolean; message: string }>>({});
  const save = async (id: string, clear = false) => {
    setBusy(id);
    try { const r = await post("/api/ai-pool/key", { provider: id, key: clear ? "" : keys[id] }); setMsg({ ...msg, [id]: r }); setKeys({ ...keys, [id]: "" }); }
    catch (e) { setMsg({ ...msg, [id]: { ok: false, message: (e as Error).message } }); }
    setBusy(null); qc.invalidateQueries({ queryKey: ["ai-pool"] });
  };
  const test = async (id: string) => {
    setBusy(id);
    try { setMsg({ ...msg, [id]: await post("/api/ai-pool/test", { provider: id }) }); } catch (e) { setMsg({ ...msg, [id]: { ok: false, message: (e as Error).message } }); }
    setBusy(null); qc.invalidateQueries({ queryKey: ["ai-pool"] });
  };
  const input = "w-full rounded-xl border border-line bg-panel2 px-3 py-2 text-sm outline-none focus:border-accent";
  return (
    <Card title={<span className="flex items-center gap-2"><KeyRound className="h-4 w-4" />Free AI providers (auto-rotating pool)</span>}
      right={<span className="text-xs text-muted">{(q.data || []).filter((p: any) => p.has_key).length} of {(q.data || []).length} connected</span>}>
      <p className="mb-4 text-sm text-muted">The bots switch to the next provider automatically when one hits its free limit. Research never uses Gemini (kept for analysis).
        Keys are saved as Windows user settings on this PC — never in a file, never shown again.</p>
      <div className="space-y-3">
        {(q.data || []).map((p: any) => (
          <div key={p.id} className="rounded-2xl border border-line bg-panel2/50 p-4">
            <div className="flex flex-wrap items-center gap-2">
              {p.has_key ? (p.paused_min ? <PauseCircle className="h-4 w-4 text-warn" /> : <CheckCircle2 className="h-4 w-4 text-up" />) : <XCircle className="h-4 w-4 text-muted" />}
              <b>{p.name}</b>
              <span className="text-xs text-muted">{p.note}</span>
              <div className="flex-1" />
              {p.has_key && <Pill kind="ok">{p.calls_today} calls today</Pill>}
              {p.paused_min > 0 && <Pill kind="warn">paused {p.paused_min} min (limit)</Pill>}
              <span className="text-[11px] text-muted">{p.roles.map((r: string) => r === "read" ? "research-read" : r === "write" ? "research-write" : r === "deep_read" ? "trusted videos (flash-lite)" : "analysis").join(" · ")}</span>
            </div>
            {(p.last_model || p.last_error) && <div className="mt-1 text-xs text-muted">{p.last_model && <>model: {p.last_model}</>}{p.last_error && <span className="text-down"> · {p.last_error}</span>}</div>}
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <div className="min-w-[240px] flex-1"><input type="password" className={input} placeholder={p.has_key ? "key saved — paste a new one to replace" : `paste your ${p.name} key`}
                value={keys[p.id] || ""} onChange={e => setKeys({ ...keys, [p.id]: e.target.value })} /></div>
              <Button small primary onClick={() => save(p.id)} disabled={!keys[p.id] || busy === p.id}>{busy === p.id ? <Spinner /> : null}Save & test</Button>
              {p.has_key && <Button small onClick={() => test(p.id)} disabled={busy === p.id}>Test</Button>}
              {p.has_key && p.id !== "gemini" && p.id !== "groq" && <Button small onClick={() => save(p.id, true)} disabled={busy === p.id}>Remove</Button>}
              <a href={p.signup} target="_blank" className="inline-flex items-center gap-1 text-xs text-accent hover:underline">get free key <ExternalLink className="h-3 w-3" /></a>
            </div>
            {msg[p.id] && <div className={`mt-2 text-xs ${msg[p.id].ok ? "text-up" : "text-down"}`}>{msg[p.id].ok ? "✓ " : "✗ "}{msg[p.id].message}</div>}
          </div>
        ))}
      </div>
    </Card>
  );
}
