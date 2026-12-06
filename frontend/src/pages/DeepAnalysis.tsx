import { useQuery } from "@tanstack/react-query";
import { Brain, Building2, Coins, Landmark, LineChart, Scale, ShieldAlert, Sparkles, Target, UserCheck } from "lucide-react";
import { api, fmt, pct, post, tone } from "../api";
import { OwnerView } from "../components/OwnerView";
import { Term } from "../components/Term";
import { Badge, Card, ErrorBox, Loading, Spinner } from "../components/ui";

const TONE_ICON: Record<string, string> = { "+": "👍", "-": "👎", "0": "ℹ️" };
const H = ({ icon, children }: { icon: any; children: any }) => <span className="flex items-center gap-2">{icon}{children}</span>;

export default function DeepAnalysis({ sym }: { sym: string }) {
  const q = useQuery({ queryKey: ["analysis", sym], queryFn: () => api(`/api/stock/${sym}/analysis`), staleTime: 600_000 });
  if (q.isLoading) return <Loading text={`Analysing ${sym}: ratios, sector, dividends, valuation… (first time ~10s)`} />;
  if (q.error) return <ErrorBox error={q.error} />;
  const a = q.data;
  const T = (k: string, label: any, value?: string, verdict?: string) => <Term k={k} value={value} verdict={verdict} symbol={sym}>{label}</Term>;
  return (
    <>
      <AIAnalyst sym={sym} />
      <OwnerView sym={sym} />

      <div className="grid gap-5 lg:grid-cols-2">
        <Valuation a={a} T={T} />
        <Card title={<H icon={<Target className="h-4 w-4" />}>Expected return</H>}>
          <div className="grid grid-cols-2 gap-3">
            <Big label={T("expected_return", "Rough yearly return", pct(a.expected.rough_yearly_return_pct), "Dividend yield + about half of recent profit growth.")} value={<span className={tone(a.expected.rough_yearly_return_pct)}>{pct(a.expected.rough_yearly_return_pct)}</span>} />
            <Big label={T("div_yield", "From dividends", pct(a.dividends.yield_pct))} value={pct(a.dividends.yield_pct)} />
          </div>
          {a.expected.next_week_range && (
            <div className="mt-4 rounded-xl border border-line bg-panel2 p-3 text-sm">
              {T("week_range", "Typical next-week range", `Rs ${fmt(a.expected.next_week_range.low)} – ${fmt(a.expected.next_week_range.high)}`)}
              <div className="num mt-1 text-lg font-semibold">Rs {fmt(a.expected.next_week_range.low)} – {fmt(a.expected.next_week_range.high)}</div>
              <div className="text-xs text-muted">± {a.expected.next_week_range.pct}% — how much {sym} usually moves in 5 trading days</div>
            </div>
          )}
          <p className="mt-3 text-xs text-muted">{a.expected.note}</p>
        </Card>
      </div>

      <Card title={<H icon={<Scale className="h-4 w-4" />}>Ratios — click any name to learn what it means</H>}>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {a.ratios.map((r: any) => (
            <div key={r.key} className="rounded-xl border border-line bg-panel2/70 p-3.5 transition hover:border-accent/40">
              <div className="flex items-start justify-between gap-2 text-xs text-muted">{T(r.key, r.label, r.display, r.verdict)}<span>{TONE_ICON[r.tone]}</span></div>
              <div className="num mt-1 text-xl font-semibold">{r.display}</div>
              <div className="mt-0.5 text-xs leading-snug text-muted">{r.verdict}</div>
            </div>
          ))}
        </div>
      </Card>

      <div className="grid gap-5 lg:grid-cols-2">
        <Sector a={a} T={T} />
        <div className="space-y-5">
          <Card title={<H icon={<Coins className="h-4 w-4" />}>Dividends</H>}>
            <div className="grid grid-cols-3 gap-3">
              <Big label={T("div_yield", "Yield", pct(a.dividends.yield_pct))} value={pct(a.dividends.yield_pct)} />
              <Big label="Per share / year" value={a.dividends.per_share_year ? `Rs ${fmt(a.dividends.per_share_year)}` : "–"} />
              <Big label={T("payout", "Payout", a.dividends.payout_pct ? `${fmt(a.dividends.payout_pct, 0)}%` : "–")} value={a.dividends.payout_pct ? `${fmt(a.dividends.payout_pct, 0)}%` : "–"} />
            </div>
            {a.dividends.sector_median_yield && <p className="mt-3 text-sm text-muted">Sector typical yield: {pct(a.dividends.sector_median_yield)}</p>}
            {a.dividends.announcements.length > 0 && (
              <ul className="mt-3 space-y-1.5 text-sm">{a.dividends.announcements.map((d: any, i: number) => (
                <li key={i} className="flex gap-3"><span className="num shrink-0 text-xs text-muted">{d.date}</span>{d.pdf ? <a href={d.pdf} target="_blank" className="hover:text-accent">{d.title}</a> : d.title}</li>))}</ul>
            )}
          </Card>
          <Card title={<H icon={<Landmark className="h-4 w-4" />}>{T("policy_rate", "Interest rate effect")}</H>}>
            <div className="mb-2 flex items-center gap-2 text-sm">
              <span className="text-muted">SBP policy rate:</span><b>{a.interest_rate.policy_rate != null ? `${a.interest_rate.policy_rate}%` : "not set"}</b>
              <Badge a={a.interest_rate.sector_sensitivity.startsWith("positive") ? "BUY" : a.interest_rate.sector_sensitivity.startsWith("negative") ? "SELL" : "HOLD"}>
                {a.interest_rate.sector_sensitivity.startsWith("positive") ? "Benefits from high rates" : a.interest_rate.sector_sensitivity.startsWith("negative") ? "Hurt by high rates" : "Little direct effect"}
              </Badge>
            </div>
            <p className="text-sm leading-relaxed">{a.interest_rate.explanation}</p>
            <p className="mt-2 text-sm text-muted">{a.interest_rate.yield_comment}</p>
          </Card>
          <Card title={<H icon={<UserCheck className="h-4 w-4" />}>{T("insider", "Insiders & directors")}</H>}>
            <p className="text-sm">{a.insiders.comment}</p>
            {a.insiders.filings.length > 0 && (
              <ul className="mt-3 space-y-1.5 text-sm">{a.insiders.filings.map((d: any, i: number) => (
                <li key={i} className="flex gap-3"><span className="num shrink-0 text-xs text-muted">{d.date}</span>{d.pdf ? <a href={d.pdf} target="_blank" className="hover:text-accent">{d.title}</a> : d.title}</li>))}</ul>
            )}
          </Card>
        </div>
      </div>

      <div className="grid gap-5 lg:grid-cols-2">
        <Card title={<H icon={<ShieldAlert className="h-4 w-4" />}>Risk</H>}>
          <div className="grid grid-cols-3 gap-3">
            <Big label={T("volatility", "Volatility", `${fmt(a.risk.volatility_pct, 0)}%`)} value={`${fmt(a.risk.volatility_pct, 0)}%`} />
            <Big label={T("beta", "Beta", fmt(a.risk.beta))} value={fmt(a.risk.beta)} />
            <Big label={T("pos_52w", "In 1-yr range", `${a.risk.pos_52w_pct}%`)} value={`${a.risk.pos_52w_pct ?? "–"}%`} />
          </div>
          {a.risk.low_52w && <RangeBar lo={a.risk.low_52w} hi={a.risk.high_52w} v={a.price} />}
        </Card>
        {a.model && (
          <Card title={<H icon={<Brain className="h-4 w-4" />}>{T("score", "Learned model's view", fmt(a.model.score), `The model rates ${sym} as ${a.model.verdict}.`)}</H>}>
            <div className="mb-3 flex items-center gap-3"><span className="num text-3xl font-semibold">{a.model.score > 0 ? "+" : ""}{fmt(a.model.score)}</span>
              <Badge a={a.model.verdict === "strong" ? "BUY" : a.model.verdict === "negative" ? "SELL" : "HOLD"}>{a.model.verdict}</Badge></div>
            <ul className="space-y-1 text-sm">{a.model.signs.map((s: any, i: number) => <li key={i}>{s.points > 0 ? "👍" : "👎"} {s.sign} <span className="text-muted">({s.points > 0 ? "+" : ""}{s.points})</span></li>)}
              {a.model.signs.length === 0 && <li className="text-muted">No strong model signs right now.</li>}</ul>
          </Card>
        )}
      </div>

      <Financials f={a.financials} />
      {a.about && <Card title={<H icon={<Building2 className="h-4 w-4" />}>About the company</H>}><p className="text-sm leading-relaxed text-muted">{a.about}</p></Card>}
      <p className="text-xs text-muted">Data: PSX Data Portal (as of {a.as_of}). Estimates are rough guides, not investment advice.</p>
    </>
  );
}

function AIAnalyst({ sym }: { sym: string }) {
  const q = useQuery({ queryKey: ["ai-analysis", sym], queryFn: () => post(`/api/stock/${sym}/ai-analysis`), staleTime: 3_600_000, retry: 0 });
  return (
    <Card title={<span className="flex items-center gap-2"><Sparkles className="h-4 w-4 text-accent" />AI analyst summary</span>}
      right={q.data?.model && <span className="text-xs text-muted">{String(q.data.model).split(" ")[0]}{q.data.cached_at ? ` · saved ${q.data.cached_at.slice(11, 16)}` : q.data.seconds ? ` · ${q.data.seconds}s` : ""}</span>}>
      {q.isLoading && <div className="flex items-center gap-2 text-sm text-muted"><Spinner />Writing a simple analysis from all the data…</div>}
      {q.error && <div className="text-sm text-down">{(q.error as Error).message}</div>}
      {q.data && (
        <div className="space-y-4 fade-in">
          <div className="flex flex-wrap items-center gap-3"><Badge a={q.data.verdict} /><span className="text-xs text-muted">{q.data.confidence}% confident</span></div>
          <p className="text-base font-medium leading-relaxed">{q.data.headline}</p>
          <div className="grid gap-4 md:grid-cols-2">
            <List title="Strengths" items={q.data.strengths} icon="👍" />
            <List title="Weaknesses" items={q.data.weaknesses} icon="👎" />
          </div>
          <div className="grid gap-3 md:grid-cols-3 text-sm">
            {[["Sector", q.data.sector_view], ["Dividend", q.data.dividend_view], ["Interest rate", q.data.rate_view]].map(([t, v]) => v && (
              <div key={t} className="rounded-xl border border-line bg-panel2 p-3"><div className="mb-1 text-xs font-semibold uppercase tracking-wider text-muted">{t}</div>{v}</div>))}
          </div>
          {q.data.price_view && <p className="rounded-xl border border-accent/30 bg-accent/5 p-3 text-sm"><b>Price: </b>{q.data.price_view}</p>}
          {q.data.what_to_watch?.length > 0 && <List title="What to watch" items={q.data.what_to_watch} icon="👀" />}
          <p className="text-sm"><b>Bottom line: </b>{q.data.bottom_line}</p>
        </div>
      )}
    </Card>
  );
}

function Valuation({ a, T }: any) {
  const v = a.valuation;
  const vals = [a.price, ...v.estimates.map((e: any) => e.value)];
  const lo = Math.min(...vals) * 0.97, hi = Math.max(...vals) * 1.03;
  const X = (x: number) => ((x - lo) / (hi - lo)) * 100;
  return (
    <Card title={<span className="flex items-center gap-2"><LineChart className="h-4 w-4" />{T("fair_value", "Fair value & expected price", v.fair_value_mid ? `Rs ${fmt(v.fair_value_mid)}` : undefined, v.upside_pct != null ? `About ${pct(v.upside_pct)} from today's price.` : undefined)}</span>}>
      <div className="mb-4 flex items-end gap-6">
        <div><div className="text-xs text-muted">Price now</div><div className="num text-2xl font-semibold">Rs {fmt(a.price)}</div></div>
        {v.fair_value_mid && <div><div className="text-xs text-muted">Fair value (middle)</div><div className="num text-2xl font-semibold">Rs {fmt(v.fair_value_mid)}</div></div>}
        {v.upside_pct != null && <div className={`num pb-1 text-lg font-semibold ${tone(v.upside_pct)}`}>{pct(v.upside_pct)}</div>}
      </div>
      {v.estimates.length > 0 && (
        <div className="relative mb-6 mt-2 h-10">
          <div className="absolute inset-x-0 top-4 h-1.5 rounded bg-panel2" />
          {v.estimates.map((e: any) => (
            <div key={e.method} className="absolute top-1 -translate-x-1/2 text-center" style={{ left: `${X(e.value)}%` }} title={`${e.method}: Rs ${fmt(e.value)}`}>
              <div className="mx-auto h-5 w-1.5 rounded bg-accent2" /><div className="num mt-0.5 whitespace-nowrap text-[10px] text-muted">{e.method}</div>
            </div>))}
          <div className="absolute top-0 -translate-x-1/2" style={{ left: `${X(a.price)}%` }} title={`Price Rs ${fmt(a.price)}`}>
            <div className="mx-auto h-7 w-1 rounded bg-text" /><div className="num whitespace-nowrap text-[10px] font-semibold">now</div>
          </div>
        </div>
      )}
      <div className="space-y-2">
        {v.estimates.map((e: any) => (
          <div key={e.method} className="rounded-xl border border-line bg-panel2/70 p-3 text-sm">
            <div className="flex items-center gap-2"><b>{e.method}</b><span className="num">Rs {fmt(e.value)}</span><span className={`num text-xs ${tone(e.upside_pct)}`}>{pct(e.upside_pct)}</span></div>
            <div className="mt-0.5 text-xs text-muted">{e.how}</div>
          </div>))}
        {v.estimates.length === 0 && <p className="text-sm text-muted">Not enough data (P/E or dividend) to estimate a fair value.</p>}
      </div>
    </Card>
  );
}

function Sector({ a, T }: any) {
  const s = a.sector_info, p = s.performance;
  return (
    <Card title={<span className="flex items-center gap-2"><Building2 className="h-4 w-4" />Sector: {s.name}</span>} right={<span className="text-xs text-muted">{s.count} listed companies</span>}>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Big label="1 month" value={<span className={tone(p?.ret_1m)}>{pct(p?.ret_1m)}</span>} />
        <Big label="3 months" value={<span className={tone(p?.ret_3m)}>{pct(p?.ret_3m)}</span>} />
        <Big label="In uptrend" value={p ? `${p.pct_uptrend}%` : "–"} />
        <Big label={T("sector_pe", "Sector P/E", fmt(s.median_pe))} value={fmt(s.median_pe)} />
      </div>
      {s.news && <div className="mt-3 rounded-xl border border-line bg-panel2 p-3 text-sm"><Badge a={s.news.view === "POSITIVE" ? "BUY" : "SELL"}>{s.news.view}</Badge> <span className="ml-1">{s.news.reason}</span></div>}
      <div className="mt-4 overflow-x-auto">
        <table className="w-full text-sm">
          <thead><tr className="text-left text-xs text-muted"><th className="pb-2">Peer</th><th className="pb-2 text-right">Price</th><th className="pb-2 text-right">{T("pe", "P/E")}</th><th className="pb-2 text-right">{T("div_yield", "Yield")}</th><th className="pb-2 text-right">1 year</th></tr></thead>
          <tbody>{s.peers.map((r: any) => (
            <tr key={r.symbol} className={`border-t border-line ${r.symbol === a.symbol ? "bg-accent/10" : ""}`}>
              <td className="py-1.5"><a href={`#/stock/${r.symbol}`} className="font-semibold hover:text-accent">{r.symbol}</a></td>
              <td className="num text-right">{fmt(r.price)}</td><td className="num text-right">{fmt(r.pe, 1)}</td>
              <td className="num text-right">{r.div_yield ? `${fmt(r.div_yield, 1)}%` : "–"}</td>
              <td className={`num text-right ${tone(r.change_1y_pct)}`}>{pct(r.change_1y_pct)}</td></tr>))}</tbody>
        </table>
      </div>
    </Card>
  );
}

function Financials({ f }: { f: any }) {
  const tbl = (t: any, title: string) => t && (
    <div className="overflow-x-auto">
      <div className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted">{title}</div>
      <table className="w-full text-sm">
        <thead><tr className="text-xs text-muted"><th className="pb-2 text-left"></th>{t.periods.map((p: string) => <th key={p} className="pb-2 text-right">{p}</th>)}</tr></thead>
        <tbody>{Object.entries(t.rows).map(([k, row]: [string, any]) => (
          <tr key={k} className="border-t border-line"><td className="py-1.5 pr-3">{k === "EPS" ? <Term k="eps">EPS</Term> : k}</td>
            {t.periods.map((p: string) => <td key={p} className={`num text-right ${row[p] != null && row[p] < 0 ? "text-down" : ""}`}>{row[p] == null ? "–" : Math.abs(row[p]) >= 1000 ? fmt(row[p] / 1000, 0) + "m" : fmt(row[p])}</td>)}</tr>))}</tbody>
      </table>
    </div>
  );
  return (
    <Card title="Financial results (PSX)">
      <div className="grid gap-6 lg:grid-cols-3">{tbl(f.annual, "Yearly")}{tbl(f.quarterly, "Quarterly")}{tbl(f.ratios, "Ratios (%)")}</div>
      <p className="mt-3 text-xs text-muted">Sales and profit in Rs (m = millions, figures reported in thousands by PSX).</p>
    </Card>
  );
}

const Big = ({ label, value }: { label: any; value: any }) => (
  <div className="rounded-xl border border-line bg-panel2/70 px-3 py-2"><div className="text-xs text-muted">{label}</div><div className="num mt-0.5 text-lg font-semibold">{value}</div></div>
);
const List = ({ title, items, icon }: { title: string; items: string[]; icon: string }) => (
  <div><div className="mb-1 text-xs font-semibold uppercase tracking-wider text-muted">{title}</div><ul className="space-y-1 text-sm">{(items || []).map((x, i) => <li key={i}>{icon} {x}</li>)}</ul></div>
);
function RangeBar({ lo, hi, v }: { lo: number; hi: number; v: number }) {
  const x = Math.max(0, Math.min(100, ((v - lo) / (hi - lo)) * 100));
  return (
    <div className="mt-4">
      <div className="relative h-2 rounded-full bg-gradient-to-r from-down/60 via-muted/40 to-up/60">
        <div className="absolute -top-1 h-4 w-1.5 -translate-x-1/2 rounded bg-text" style={{ left: `${x}%` }} />
      </div>
      <div className="num mt-1 flex justify-between text-xs text-muted"><span>1-yr low Rs {fmt(lo)}</span><span>now Rs {fmt(v)}</span><span>1-yr high Rs {fmt(hi)}</span></div>
    </div>
  );
}
