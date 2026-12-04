import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { api, fmt, pct, tone } from "../api";
import { AIOpinion } from "../components/AIOpinion";
import { CandleChart } from "../components/charts";
import { Badge, Card, ErrorBox, ICON, Loading, Stat } from "../components/ui";
import { Term } from "../components/Term";
import DeepAnalysis from "./DeepAnalysis";

export default function Stock({ param }: { param?: string }) {
  const settings = useQuery({ queryKey: ["settings"], queryFn: () => api("/api/settings") });
  const syms: string[] = settings.data ? [...new Set<string>([...settings.data.positions.map((p: any) => p.symbol), ...settings.data.watchlist])] : [];
  const [sym, setSym] = useState(param || "");
  const [input, setInput] = useState(param || "");
  useEffect(() => { if (param) { setSym(param.toUpperCase()); setInput(param.toUpperCase()); } }, [param]);
  useEffect(() => { if (!sym && syms.length) { setSym(syms[0]); setInput(syms[0]); } }, [syms.length]);
  const open = (s: string) => { const x = s.trim().toUpperCase(); if (x) window.location.hash = `/stock/${x}`; };
  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted" />
          <input list="syms" value={input} onChange={e => setInput(e.target.value)} onKeyDown={e => e.key === "Enter" && open(input)}
            placeholder="Symbol e.g. PPL" className="w-56 rounded-xl border border-line bg-panel2 py-2 pl-9 pr-3 text-sm uppercase outline-none focus:border-accent" />
          <datalist id="syms">{syms.map(s => <option key={s} value={s} />)}</datalist>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {syms.slice(0, 14).map(s => (
            <button key={s} onClick={() => open(s)} className={`rounded-lg px-2.5 py-1 text-xs font-semibold transition ${s === sym ? "bg-accent text-white" : "border border-line bg-panel2 text-muted hover:text-text"}`}>{s}</button>
          ))}
        </div>
      </div>
      {sym && <StockView sym={sym} />}
    </>
  );
}

function StockView({ sym }: { sym: string }) {
  const q = useQuery({ queryKey: ["stock", sym], queryFn: () => api(`/api/stock/${sym}`) });
  if (q.isLoading) return <Loading text={`Loading ${sym}…`} />;
  if (q.error) return <ErrorBox error={q.error} />;
  const d = q.data;
  return (
    <>
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Stat label={`${d.symbol} price`} value={`Rs ${fmt(d.price)}`} />
        <Stat label="Signal" value={<Badge a={d.signal} />} sub={`score ${d.score > 0 ? "+" : ""}${d.score}`} />
        <Stat label={<Term k="pe" value={d.pe ? fmt(d.pe, 1) : undefined} symbol={d.symbol}>P/E (price vs profits)</Term> as any} value={d.pe ? fmt(d.pe, 1) : "–"} sub={d.pe ? (d.pe <= 8 ? "cheap" : d.pe >= 18 ? "expensive" : "fair") : ""} />
        <Stat label="1-year change" value={<span className={tone(d.change_1y_pct)}>{pct(d.change_1y_pct)}</span>} />
      </div>
      <Card title={`${d.symbol} — daily candles`}>
        <CandleChart symbol={d.symbol} />
      </Card>
      <DeepAnalysis sym={d.symbol} />
      <div className="grid gap-5 lg:grid-cols-2">
        <Card title="In simple words">
          <p className="mb-3 text-sm leading-relaxed">{d.summary}</p>
          <ul className="mb-4 space-y-1 text-sm">{d.reasons.map(([t, tn]: [string, "+" | "-" | "0"], i: number) => <li key={i}>{ICON[tn]} {t}</li>)}</ul>
          <AIOpinion symbol={d.symbol} />
        </Card>
        <Card title="Latest company announcements">
          <ul className="space-y-2 text-sm">
            {d.announcements.length === 0 && <li className="text-muted">none</li>}
            {d.announcements.map((a: any, i: number) => (
              <li key={i} className="flex gap-3"><span className="num shrink-0 text-xs text-muted">{a.date}</span>
                {a.pdf ? <a href={a.pdf} target="_blank" className="hover:text-accent">{a.title}</a> : <span>{a.title}</span>}</li>
            ))}
          </ul>
        </Card>
      </div>
    </>
  );
}
