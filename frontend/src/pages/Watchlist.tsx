import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { CandlestickChart, RefreshCw } from "lucide-react";
import { api, fmt, pct, tone, WatchStock } from "../api";
import { AIOpinion } from "../components/AIOpinion";
import { Sparkline } from "../components/charts";
import { Badge, Button, ErrorBox, Loading, Pill, Signs, Spinner, Stat } from "../components/ui";
import { CountUp } from "../components/premium";
import { Term } from "../components/Term";

const FILTERS = ["ALL", "BUY", "SELL", "HOLD"] as const;

export default function Watchlist(_: any) {
  const [force, setForce] = useState(0);
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>("ALL");
  const q = useQuery({
    queryKey: ["watchlist", force],
    queryFn: () => api<{ as_of: string; fetched_at: string; stocks: WatchStock[] }>(`/api/watchlist${force ? "?refresh=true" : ""}`),
  });
  if (q.isLoading) return <Loading text="Loading your watchlist…" />;
  if (q.error) return <ErrorBox error={q.error} />;
  const w = q.data!;
  const n = (k: string) => w.stocks.filter(s => s.signal === k).length;
  const shown = w.stocks.filter(s => filter === "ALL" || s.signal === filter);
  return (
    <>
      <div className="stagger grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Stat label="Buy signals" value={<span className="text-up"><CountUp value={n("BUY")} /></span>} accent="var(--up)" />
        <Stat label="Sell signals" value={<span className="text-down"><CountUp value={n("SELL")} /></span>} accent="var(--down)" />
        <Stat label="Hold" value={<CountUp value={n("HOLD")} />} accent="var(--muted)" />
        <Stat label="Prices as of" value={<span className="text-lg">{w.as_of}</span>} sub={`fetched ${w.fetched_at?.slice(11, 16)}`} />
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {FILTERS.map(f => (
          <button key={f} onClick={() => setFilter(f)}
            className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition ${filter === f ? "bg-accent text-white" : "border border-line bg-panel2 text-muted hover:text-text"}`}>
            {f === "ALL" ? `All (${w.stocks.length})` : `${f} (${n(f)})`}
          </button>
        ))}
        <div className="flex-1" />
        <Button onClick={() => setForce(Date.now())} disabled={q.isFetching}>{q.isFetching ? <Spinner /> : <RefreshCw className="h-4 w-4" />}Refresh from PSX</Button>
      </div>
      <div className="stagger grid gap-5 md:grid-cols-2 2xl:grid-cols-3">
        {shown.map(s => <StockCard key={s.symbol} s={s} />)}
      </div>
    </>
  );
}

function StockCard({ s }: { s: WatchStock }) {
  if (s.error) return <div className="glass rounded-2xl p-5"><b>{s.symbol}</b> <span className="text-sm text-down">{s.error}</span></div>;
  const last = s.chart[s.chart.length - 1];
  const value = s.pe ? (s.pe <= 8 ? "cheap" : s.pe >= 18 ? "expensive" : "fair") : "–";
  return (
    <div className="glass glow-card group flex flex-col gap-3 rounded-2xl p-5 transition duration-300 hover:-translate-y-1 hover:shadow-2xl hover:shadow-accent/10 fade-in">
      <div className="flex items-center gap-2">
        <a href={`#/stock/${s.symbol}`} className="text-lg font-bold tracking-tight hover:text-accent">{s.symbol}</a>
        {s.held && <Pill>you own</Pill>}
        <div className="flex-1" />
        <Badge a={s.signal}>{s.signal} {s.score > 0 ? "+" : ""}{s.score}</Badge>
      </div>
      <div className="num flex items-baseline gap-2">
        <span className="text-2xl font-semibold">Rs {fmt(s.price)}</span>
        <span className={`text-sm ${tone(s.ytd_pct)}`}>{pct(s.ytd_pct)} YTD</span>
      </div>
      <Sparkline rows={s.chart} height={120} />
      <div className="grid grid-cols-2 gap-3 text-xs">
        <Block title="Technical" rows={[
          [<Term k="trend" symbol={s.symbol} value={s.trend}>Trend</Term>, <span className={s.trend === "Up" ? "text-up" : "text-down"}>{s.trend === "Up" ? "▲ Up" : "▼ Down"}</span>],
          [<Term k="rsi" symbol={s.symbol} value={fmt(s.rsi, 0)}>RSI</Term>, fmt(s.rsi, 0)],
          ["vs 20-day avg", last?.sma20 ? (s.price >= last.sma20 ? "above" : "below") : "–"],
          ["52-week", s.range_52w || "–"],
        ]} />
        <Block title="Fundamental" rows={[
          [<Term k="pe" symbol={s.symbol} value={s.pe ? fmt(s.pe, 1) : undefined}>P/E</Term>, s.pe ? fmt(s.pe, 1) : "–"],
          ["Value", value],
          ["YTD", <span className={tone(s.ytd_pct)}>{pct(s.ytd_pct)}</span>],
          ["1 year", <span className={tone(s.change_1y_pct)}>{pct(s.change_1y_pct)}</span>],
        ]} />
      </div>
      <p className="text-sm leading-relaxed">{s.summary}</p>
      <Signs reasons={s.reasons} technical={s.technical} />
      <div className="mt-auto flex flex-wrap items-start gap-2 border-t border-line pt-3">
        <a href={`#/stock/${s.symbol}`}><Button small><CandlestickChart className="h-3.5 w-3.5" />Full analysis</Button></a>
        <div className="min-w-[200px] flex-1"><AIOpinion symbol={s.symbol} compact /></div>
      </div>
    </div>
  );
}

function Block({ title, rows }: { title: string; rows: [any, any][] }) {
  return (
    <div className="rounded-xl border border-line bg-panel2/60 p-3">
      <div className="mb-1.5 text-[10px] font-semibold uppercase tracking-wider text-muted">{title}</div>
      {rows.map(([k, v], i) => (
        <div key={i} className="num flex justify-between gap-2 py-0.5"><span className="text-muted">{k}</span><span className="text-right font-medium">{v}</span></div>
      ))}
    </div>
  );
}
