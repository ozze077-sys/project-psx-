import { useState } from "react";
import { Sparkles, Zap } from "lucide-react";
import { AIOpinion as AI, post } from "../api";
import { Badge, Button, Pill, Spinner } from "./ui";
import { YouTubeBuzz } from "./Safety";

export function AIOpinion({ symbol, compact }: { symbol: string; compact?: boolean }) {
  const [data, setData] = useState<AI | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const ask = async (fresh = false) => {
    setBusy(true); setErr("");
    try { setData(await post<AI>(`/api/stock/${symbol}/review${fresh ? "?fresh=true" : ""}`)); }
    catch (e) { setErr((e as Error).message); }
    setBusy(false);
  };
  if (!data)
    return (
      <div>
        <Button small={compact} onClick={() => ask()} disabled={busy}>
          {busy ? <Spinner /> : <Sparkles className="h-4 w-4" />} {busy ? "Asking Groq + Gemini…" : "AI opinion (Groq + Gemini)"}
        </Button>
        {err && <div className="mt-2 text-xs text-down">{err}</div>}
      </div>
    );
  const op = data.opinions || {};
  return (
    <div className="space-y-3 fade-in">
      <div className="flex flex-wrap items-center gap-2">
        <Badge a={data.verdict} />
        <span className="text-xs text-muted">{data.confidence}% confident</span>
        {data.agree === true && <Pill kind="ok">✓ both AIs agree</Pill>}
        {data.agree === false && <Pill kind="warn">⚠ AIs disagree</Pill>}
        {data.cached_at && <span className="text-xs text-muted">saved {data.cached_at.slice(11, 16)}</span>}
        <div className="flex-1" />
        <button className="text-xs text-accent hover:underline" onClick={() => ask(true)} disabled={busy}>{busy ? "asking…" : "ask again"}</button>
      </div>
      <p className="text-sm leading-relaxed">{data.summary}</p>
      {data.risks?.length > 0 && <ul className="space-y-0.5 text-xs text-muted">{data.risks.map((r, i) => <li key={i}>⚠ {r}</li>)}</ul>}
      <YouTubeBuzz b={(data as any).youtube_buzz} />
      {!compact && (
        <div className="grid gap-2 sm:grid-cols-2">
          {[["groq", "Groq", <Zap key="z" className="h-3.5 w-3.5" />], ["gemini", "Gemini", <Sparkles key="s" className="h-3.5 w-3.5" />]].map(([k, name, icon]) => {
            const o = op[k as string];
            return (
              <div key={k as string} className="rounded-xl border border-line bg-panel2 p-3 text-xs">
                <div className="mb-1 flex items-center gap-1.5 font-semibold">{icon}{name}
                  {o && <><Badge a={o.verdict} /><span className="font-normal text-muted">{o.confidence}%{o.seconds ? ` · ${o.seconds}s` : ""}</span></>}
                </div>
                <div className="text-muted">{o ? o.summary : "not configured"}</div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
