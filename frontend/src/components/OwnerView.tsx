import { useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpenCheck, FileText } from "lucide-react";
import { api, fmt, post } from "../api";
import { Button, Card, Pill, Spinner } from "./ui";

/* Owner's view — Abdul Rehman Najam style questions, answered only from the company's own annual report.
   AI copies numbers with their page; our code checks each number is printed there, then does the maths. */

const KIND: Record<string, { pill: "ok" | "warn" | "bad" | "muted"; icon: string }> = {
  good: { pill: "ok", icon: "✅" }, watch: { pill: "warn", icon: "⚠️" }, bad: { pill: "bad", icon: "🚩" }, info: { pill: "muted", icon: "ℹ️" },
};

const num = (v: any, d = 0) => (v == null ? "–" : fmt(v, d));

export function OwnerView({ sym }: { sym: string }) {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["owner", sym], queryFn: () => api(`/api/stock/${sym}/owner`), staleTime: 60_000,
    refetchInterval: (qq) => ((qq.state.data as any)?.job?.status === "working" ? 4000 : false),
  });
  const o = q.data;
  const job = o?.job;
  const working = job?.status === "working";
  const read = async () => { await post(`/api/stock/${sym}/owner`); qc.invalidateQueries({ queryKey: ["owner", sym] }); };
  const m = o?.metrics;
  const f = o?.facts;

  return (
    <Card title={<span className="flex items-center gap-2"><BookOpenCheck className="h-4 w-4 text-accent" />Owner's view — from the company's own report</span>}
      right={<Button small onClick={read} disabled={working}>{working ? <><Spinner /> reading…</> : o?.status === "ready" ? "Read again" : "Read latest report"}</Button>}>
      <p className="mb-3 text-xs text-muted">
        Questions an owner asks (the way Abdul Rehman Najam studies a company). AI copies numbers off the report pages; our code checks each one is
        really printed on that page and does all the maths itself. Numbers that don't match are thrown away, never guessed.
      </p>
      {working && <p className="flex items-center gap-2 text-sm"><Spinner /> {job.step} — about 1–2 minutes.</p>}
      {job?.status === "failed" && <p className="rounded-xl bg-down/8 p-3 text-sm text-down">Couldn't read the report: {job.step}</p>}
      {o?.status === "none" && !working && <p className="text-sm text-muted">Not read yet. Press <b>Read latest report</b> (annual report, or the latest quarterly if PSX no longer lists the annual) — it uses an analysis key (1–2 minutes).</p>}

      {o?.status === "ready" && m && (
        <>
          <div className="mb-3 flex flex-wrap items-center gap-2 text-xs">
            <a href={o.pdf} target="_blank" className="flex items-center gap-1 hover:text-accent"><FileText className="h-3.5 w-3.5" />{o.title}</a>
            {m.is_bank && <Pill kind="muted">bank format</Pill>}
            <Pill kind={m.verified === m.checked ? "ok" : "warn"}>{m.verified}/{m.checked} numbers found on their page</Pill>
            <span className="text-muted">read {o.made_at?.replace("T", " ").slice(0, 16)} · {m.model}</span>
          </div>

          <div className="space-y-2">
            {(m.checklist || []).map((c: any, i: number) => (
              <div key={i} className="flex gap-3 rounded-xl border border-line bg-panel2/60 p-3 text-sm">
                <span className="text-base leading-5">{KIND[c.kind]?.icon}</span>
                <div><div className="font-semibold">{c.q}</div><div className="text-muted">{c.why}</div></div>
              </div>
            ))}
          </div>

          <Scenarios s={o.scenarios} />

          <div className="mt-4 grid gap-2 text-sm sm:grid-cols-3 lg:grid-cols-4">
            {(m.is_bank ? [
              ["ROE (yearly)", m["roe_%"], "%"], ["ROA (yearly)", m["roa_%"], "%"], ["CASA", m["casa_%"], "%"], ["Current deposits", m["current_deposits_%"], "%"],
              ["ADR (lending)", m["adr_%"], "%"], ["Investments / deposits", m["ids_%"], "%"], ["Bad loans (NPL)", m["npl_ratio_%"], "%"], ["NPL covered", m["coverage_%"], "%"],
              ["CAR", m["car_%"], "%"], ["Cost / income", m["cost_to_income_%"], "%"], ["Profit growth", m["profit_growth_%"], "%"], ["Dividend payout", m["payout_%"], "%"],
            ] : [
              ["ROIC", m["roic_%"], "%"], ["ROE", m["roe_%"], "%"], ["Gross margin", m["gross_margin_%"], "%"], ["Operating margin", m["operating_margin_%"], "%"],
              ["Sales growth", m["revenue_growth_%"], "%"], ["Profit growth", m["profit_growth_%"], "%"], ["Tax rate", m["tax_rate_%"], "%"], ["Dividend payout", m["payout_%"], "%"],
              ["Stock days", m.inventory_days, " d"], ["Customer days", m.receivable_days, " d"], ["Supplier days", m.payable_days, " d"], ["Cash cycle", m.cash_cycle_days, " d"],
            ]).map(([k, v, u]) => (
              <div key={k as string} className="rounded-lg bg-panel2 px-3 py-2">
                <div className="text-[11px] text-muted">{k}</div>
                <div className="num font-semibold">{v == null ? "–" : `${num(v, 1)}${u}`}</div>
              </div>
            ))}
          </div>

          {f?.facts?.length > 0 && (
            <div className="mt-4">
              <div className="mb-1 text-xs font-semibold uppercase text-muted">From the directors' report (numbers checked)</div>
              <ul className="space-y-1 text-sm">
                {f.facts.map((x: any, i: number) => <li key={i}>• {x.point} <span className="text-xs text-muted">p.{x.page}</span></li>)}
              </ul>
            </div>
          )}

          {f?.related_parties?.length > 0 && (
            <details className="mt-4 text-sm">
              <summary className="cursor-pointer text-xs font-semibold uppercase text-muted">Related-party deals ({f.related_parties.length}) — money with group companies & insiders</summary>
              <table className="mt-2 w-full text-xs">
                <tbody>
                  {f.related_parties.map((r: any, i: number) => (
                    <tr key={i} className="border-t border-line">
                      <td className="py-1 pr-2">{r.party}</td><td className="pr-2 text-muted">{r.nature}</td>
                      <td className="num pr-2 text-right">{num(r.amount)}</td>
                      <td className="num text-right text-muted">{r["%_of_op_profit"] != null ? `${fmt(r["%_of_op_profit"], 1)}% of op. profit` : ""} · p.{r.page}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="mt-1 text-xs text-muted">Amounts in Rs {m.unit_money}. 🚩 is raised only for rent / royalty / fees paid outside subsidiaries above 5% of operating profit.</p>
            </details>
          )}
          {m.period_months && m.period_months !== 12 && <p className="mt-3 text-xs text-muted">From a {m.period_months}-month report — returns and "days" are shown at a yearly pace.</p>}
          <p className="mt-3 text-xs text-muted">This is the company's latest report — it tells you how good the business is, not where the price goes next week.</p>
        </>
      )}
    </Card>
  );
}

const CALL: Record<string, "ok" | "warn" | "bad"> = { "Accumulate / SIP": "ok", "Fair — buy slowly (SIP)": "warn", "Wait & Watch": "bad" };

function Scenarios({ s }: { s: any }) {
  if (!s) return null;
  if (!s.ok) return <p className="mt-4 rounded-xl bg-panel2 p-3 text-xs text-muted">Forward value: {s.why}</p>;
  return (
    <div className="mt-4 rounded-xl border border-line p-3">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="text-xs font-semibold uppercase text-muted">Next year — bear / base / bull</span>
        <Pill kind={CALL[s.call] || "muted"}>{s.call}</Pill>
        <span className="text-xs text-muted">horizon {s.horizon}</span>
      </div>
      <p className="mb-3 text-sm">{s.why}</p>
      <div className="grid gap-2 sm:grid-cols-3">
        {s.rows.map((r: any) => (
          <div key={r.case} className={`rounded-lg p-2.5 text-center ${r.case === "Base" ? "bg-accent/10" : "bg-panel2"}`}>
            <div className="text-[11px] text-muted">{r.case} · growth {r["growth_%"] > 0 ? "+" : ""}{fmt(r["growth_%"], 1)}%</div>
            <div className="num text-lg font-bold">Rs {fmt(r.value, 0)}</div>
            <div className="num text-[11px] text-muted">EPS {fmt(r.eps)} × P/E {fmt(r.pe, 1)} · <span className={r["vs_price_%"] >= 0 ? "text-up" : "text-down"}>{r["vs_price_%"] > 0 ? "+" : ""}{fmt(r["vs_price_%"], 0)}%</span></div>
          </div>
        ))}
      </div>
      <p className="mt-2 text-xs leading-relaxed text-muted">
        Price Rs {fmt(s.price)} · safe entry Rs {fmt(s.entry, 0)} (base − 20%). Last-12-month EPS Rs {fmt(s.eps_ttm)} ({s.ttm_how}; {fmt(s.shares_m, 0)}m shares).
        Growth from last year {s.growth_from?.["last_year_%"] ?? "–"}% and latest period {s.growth_from?.["latest_quarter_yoy_%"] ?? "–"}%, kept between −15% and +20%.
        P/E = sector {fmt(s.sector_pe, 1)} × quality {fmt(s.quality_x)} ({s.good} green, {s.bad} red checks) = {fmt(s.pe_used, 1)}; the market is paying {fmt(s.market_pe_on_base_eps, 1)}× base EPS today.
      </p>
    </div>
  );
}
