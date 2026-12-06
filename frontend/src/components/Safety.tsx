import { useQuery } from "@tanstack/react-query";
import { BellRing, FlaskConical, Rocket, Youtube } from "lucide-react";
import { api, fmt } from "../api";
import { Badge, Card, Pill } from "./ui";

/* Built from the Planner suggestions the master approved (06-Dec):
   bot orders today + end-of-session report, honest rolling test after charges, 20-day breakouts, YouTube buzz. */

const ST = (s: string): "ok" | "bad" | "warn" | "muted" =>
  s === "FILLED" ? "ok" : s.startsWith("REJECTED") ? "bad" : s.startsWith("EXPIRED") ? "muted" : "warn";

export function OrdersAndReport({ orders, reports }: { orders: any[]; reports: any[] }) {
  const r = reports?.[0];
  return (
    <Card title={<span className="flex items-center gap-2"><BellRing className="h-4 w-4" />Bot orders today & end-of-session report</span>}
      right={<span className="text-xs text-muted">pending orders checked every minute · alert after 5 min</span>}>
      {!orders?.length && <p className="text-sm text-muted">No real orders sent by the bot today.</p>}
      {orders?.length > 0 && (
        <div className="space-y-2">
          {orders.map(o => (
            <div key={o.id} className="flex flex-wrap items-center gap-2 rounded-xl border border-line bg-panel2/60 p-3 text-sm">
              <span className="num text-xs text-muted">#{o.id} · {o.sent_at}</span>
              <Badge a={o.side} /><b>{o.qty} {o.symbol}</b><span className="num">@ Rs {fmt(o.price)}</span>
              <div className="flex-1" />
              {o.alerted ? <Pill kind="warn">alert sent</Pill> : null}
              <Pill kind={ST(o.status)}>{o.status}</Pill>
            </div>
          ))}
          <p className="text-xs text-muted">Orders not filled expire by themselves when the session ends. To cancel earlier: Trade Cast → Order → Outstanding Log (the bot never cancels by itself).</p>
        </div>
      )}
      <div className="mt-4 border-t border-line pt-4">
        <div className="mb-1 text-xs font-semibold uppercase text-muted">Last session report {r ? `· ${r.created_at?.replace("T", " ").slice(0, 16)}` : ""}</div>
        {r ? (
          <>
            <p className="text-sm leading-relaxed">{r.summary}</p>
            {r.holdings?.length > 0 && (
              <div className="mt-2 flex flex-wrap gap-1.5">
                {r.holdings.slice(0, 12).map((h: any) => (
                  <span key={h.symbol} className="num rounded-md bg-panel2 px-2 py-0.5 text-xs">{h.symbol} {h.qty}×{fmt(h.price)}
                    <span className={h.change > 0 ? " text-up" : h.change < 0 ? " text-down" : ""}> {h.change > 0 ? "+" : ""}{fmt(h.change)}</span></span>))}
              </div>
            )}
          </>
        ) : <p className="text-sm text-muted">Written automatically when the market closes (and at the Friday midday break).</p>}
      </div>
    </Card>
  );
}

export function HonestTest() {
  const q = useQuery({ queryKey: ["validation"], queryFn: () => api("/api/model/validation"), staleTime: 3600_000 });
  const v = q.data;
  return (
    <Card title={<span className="flex items-center gap-2"><FlaskConical className="h-4 w-4" />Honest test — after real charges</span>}
      right={v?.made_at && <span className="text-xs text-muted">tested {v.made_at.replace("T", " ").slice(0, 16)}</span>}>
      {q.isLoading && <p className="text-sm text-muted">Testing the model on past data (about a minute the first time each day)…</p>}
      {v?.folds?.length > 0 && (
        <>
          <p className="text-sm leading-relaxed">
            The model learned only from the past, then picked {v.top_n} shares a day in the next {v.fold_days} trading days it had never seen — repeated {v.folds.length} times.
            After charges (about {fmt(v.avg_charges_pct ?? v["avg_charges_%"])}% per trade) its picks beat the average share by <b className={v["avg_excess_after_charges_%"] > 0 ? "text-up" : "text-down"}>{v["avg_excess_after_charges_%"] > 0 ? "+" : ""}{fmt(v["avg_excess_after_charges_%"])}%</b> per {v.horizon_days}-day trade,
            and came out ahead in <b>{v.folds_beating_market_after_charges} of {v.folds.length}</b> periods.
          </p>
          <div className="mt-3 grid gap-2 sm:grid-cols-3 lg:grid-cols-6">
            {v.folds.map((f: any) => {
              const x = f["avg_excess_after_charges_%"];
              return (
                <div key={f.from} className={`rounded-xl border p-2.5 text-center ${x > 0 ? "border-up/30 bg-up/5" : "border-down/30 bg-down/5"}`}>
                  <div className="text-[11px] text-muted">{f.from.slice(2, 7)} → {f.to.slice(2, 7)}</div>
                  <div className={`num text-lg font-bold ${x > 0 ? "text-up" : "text-down"}`}>{x > 0 ? "+" : ""}{fmt(x)}%</div>
                  <div className="text-[10px] text-muted">before charges {f["avg_excess_%"] > 0 ? "+" : ""}{fmt(f["avg_excess_%"])}%</div>
                </div>
              );
            })}
          </div>
          <p className="mt-2 text-xs text-muted">Green = the picks beat the market in that period after paying charges; red = they lost to it. Past results don't promise future ones — the latest period matters most.</p>
        </>
      )}
    </Card>
  );
}

export function Breakouts() {
  const q = useQuery({ queryKey: ["breakouts"], queryFn: () => api("/api/breakouts"), staleTime: 600_000 });
  const b = q.data;
  return (
    <Card title={<span className="flex items-center gap-2"><Rocket className="h-4 w-4" />20-day breakouts</span>}
      right={b && <span className="text-xs text-muted">PSX close {b.day} · {b.count} found</span>}>
      <p className="mb-3 text-sm text-muted">Shares that closed above their highest price of the last 20 days, on at least 1.5× normal volume, after a steady 60 days.</p>
      {b?.stocks?.length === 0 && <p className="text-sm text-muted">No breakouts on the last trading day.</p>}
      <div className="grid gap-2 md:grid-cols-2">
        {(b?.stocks || []).map((s: any) => (
          <a key={s.symbol} href={`#/stock/${s.symbol}`} className="flex items-center gap-3 rounded-xl border border-line bg-panel2/60 p-3 text-sm hover:border-accent">
            <b className="w-16">{s.symbol}</b>
            <span className="num">Rs {fmt(s.close)}</span>
            <span className="num text-xs text-up">+{fmt(s.above_pct ?? s["above_%"])}% over 20-day high</span>
            <div className="flex-1" />
            <span className="num text-xs text-muted">vol {s.volume_x}× · steady {fmt(s.sharpe_60d)}</span>
          </a>
        ))}
      </div>
      {b?.tested && <p className="mt-3 rounded-xl bg-warn/8 p-3 text-xs leading-relaxed"><b>Tested on {b.tested.on}:</b> {b.tested.plain}</p>}
    </Card>
  );
}

export function YouTubeBuzz({ b }: { b: any }) {
  if (!b) return null;
  return (
    <div className="rounded-xl border border-line bg-panel2 p-3 text-xs">
      <div className="mb-1 flex flex-wrap items-center gap-1.5 font-semibold"><Youtube className="h-3.5 w-3.5 text-down" />YouTube buzz
        <Pill kind={b.trust === "high" ? "ok" : b.trust === "low" ? "bad" : "warn"}>credibility {b.avg_credibility}/100</Pill>
        <Pill>{b.verdict === "MIXED" ? "mixed views" : `leans ${b.verdict}`}</Pill>
      </div>
      <p className="text-muted">{b.plain} This is shown next to the AI opinion — it does not change it.</p>
      <ul className="mt-1.5 space-y-0.5">
        {b.views.slice(0, 4).map((v: any, i: number) => (
          <li key={i}><a href={`https://www.youtube.com/watch?v=${v.video}`} target="_blank" className="hover:text-accent">
            <b>{v.view || "—"}</b> · {v.trusted ? "⭐ " : ""}{v.channel} <span className="text-muted">({v.credibility}/100){v.reason ? ` — ${v.reason}` : ""}</span></a></li>
        ))}
      </ul>
    </div>
  );
}
