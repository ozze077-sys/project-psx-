import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Gauge, Newspaper, RefreshCw, TrendingUp, Wallet } from "lucide-react";
import { api, fmt, pct, post, tone } from "../api";
import { Badge, Button, Card, ErrorBox, Loading, Signs, Spinner, Stat } from "../components/ui";
import { CountUp } from "../components/premium";

export default function Plan(_: any) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["brief"], queryFn: () => api("/api/brief") });
  const run = useMutation({ mutationFn: () => post("/api/brief/run"), onSuccess: () => qc.invalidateQueries({ queryKey: ["brief"] }) });
  if (q.isLoading) return <Loading text="Loading morning brief…" />;
  if (q.error) return <ErrorBox error={q.error} />;
  const b = q.data;
  const runBtn = (
    <Button primary onClick={() => run.mutate()} disabled={run.isPending}>
      {run.isPending ? <Spinner /> : <RefreshCw className="h-4 w-4" />}{run.isPending ? "Running (1–3 min)…" : "Run brief now"}
    </Button>
  );
  if (!b?.plan) return <Card title="No morning brief yet" right={runBtn}><p className="text-sm text-muted">Run the brief to get today's plan.</p></Card>;
  const r = b.regime, v = b.ai_view || {}, k = r.kse100 || {};
  return (
    <>
      <div className="flex flex-wrap items-center gap-3">
        <p className="text-sm text-muted">Generated {b.generated_at.replace("T", " ")} · PSX session {r.last_session}{v.source ? ` · AI: ${v.source}` : ""}</p>
        <div className="flex-1" />{runBtn}
      </div>
      {run.error && <ErrorBox error={run.error} />}
      <div className="stagger grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Stat label="Market mood" icon={<Gauge className="h-3.5 w-3.5" />} value={<Badge a={r.regime} />} sub={`${r.advancers} up · ${r.decliners} down`} />
        <Stat label="KSE-100" icon={<TrendingUp className="h-3.5 w-3.5" />} value={<CountUp value={k.current} />} sub={<span className={tone(k.change_pct)}>{pct(k.change_pct)} today</span>} />
        <Stat label="Shares in uptrend" value={<CountUp value={r.pct_above_sma50} suffix="%" />} sub="above their 50-day average" />
        <Stat label="USD / PKR" icon={<Wallet className="h-3.5 w-3.5" />} value={<CountUp value={b.macro?.usd_pkr} decimals={2} />} />
      </div>
      {b.cautious_mode && <div className="rounded-xl border border-warn/30 bg-warn/10 p-3 text-sm text-warn">The market looks risky today — buys need stronger signs and orders are half size.</div>}
      <div className="grid gap-5 lg:grid-cols-2">
        <Card title="Economy & outlook" right={v.market_outlook && <Badge a={v.market_outlook} />}>
          <p className="text-sm">{v.outlook_reason}</p>
          <p className="mt-2 text-sm text-muted">{v.macro_summary}</p>
          {v.key_risks?.length > 0 && <ul className="mt-3 space-y-1 text-sm">{v.key_risks.map((x: string, i: number) => <li key={i}>⚠ {x}</li>)}</ul>}
        </Card>
        <Card title={<span className="flex items-center gap-2"><Newspaper className="h-4 w-4" />Headlines</span>}>
          <ul className="space-y-2 text-sm">
            {(b.headlines || []).slice(0, 8).map((h: any, i: number) => (
              <li key={i}><a href={h.link} target="_blank" className="hover:text-accent">{h.title}</a> <span className="text-xs text-muted">· {h.source}</span></li>
            ))}
          </ul>
        </Card>
      </div>
      <Card title="Plan for today">
        <div className="stagger space-y-3">{b.plan.map((e: any) => <PlanRow key={e.symbol} e={e} />)}</div>
      </Card>
    </>
  );
}

function PlanRow({ e }: { e: any }) {
  const hot = e.action === "BUY" || e.action === "SELL";
  return (
    <div className={`rounded-xl border p-4 transition hover:border-accent/40 ${hot ? "border-line bg-panel2" : "border-line/60"}`}>
      <div className="flex flex-wrap items-center gap-3">
        <Badge a={e.action} />
        <a href={`#/stock/${e.symbol}`} className="text-base font-semibold hover:text-accent">{e.symbol}</a>
        <span className="text-xs text-muted">{e.sector}{e.source === "holding" ? " · you own this" : e.source === "scan" ? " · market scan" : ""}</span>
        <div className="flex-1" />
        <span className="num text-sm text-muted">Rs {fmt(e.price)} · score {e.score > 0 ? "+" : ""}{e.score}</span>
      </div>
      {e.action === "BUY" && (
        <div className="num mt-2 flex flex-wrap gap-x-5 gap-y-1 text-sm">
          <span>Buy ≤ <b>Rs {fmt(e.limit_price)}</b></span><span>Qty <b>{e.qty}</b></span>
          <span className="text-down">Stop <b>Rs {fmt(e.stop_loss)}</b></span><span className="text-up">Target <b>Rs {fmt(e.take_profit)}</b></span>
        </div>
      )}
      {e.action === "SELL" && <div className="num mt-2 text-sm">Sell <b>{e.qty}</b> at <b>Rs {fmt(e.limit_price)}</b></div>}
      <p className="mt-2 text-sm">{e.plain_summary}</p>
      <div className="mt-2"><Signs reasons={e.plain_reasons || []} technical={e.reasons} /></div>
    </div>
  );
}
