import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Zap } from "lucide-react";
import { api, fmt, pct, post, Status, tone } from "../api";
import { DivergingBars } from "../components/charts";
import { Badge, Button, Card, ErrorBox, Loading, Spinner } from "../components/ui";
import { Breakouts, HonestTest } from "../components/Safety";

export default function Report({ status }: { status: Status | null }) {
  const qc = useQueryClient();
  const [date, setDate] = useState<string | null>(null);
  const dates = useQuery({ queryKey: ["report-dates"], queryFn: () => api<{ date: string; picks_for: string }[]>("/api/report/dates") });
  const sel = date ?? dates.data?.[0]?.date ?? null;
  const rep = useQuery({ queryKey: ["report", sel], queryFn: () => api(`/api/report?date=${sel}`), enabled: !!sel });
  const model = useQuery({ queryKey: ["model"], queryFn: () => api<{ factor: string; points: number; sign: string }[]>("/api/model") });
  const run = useMutation({
    mutationFn: () => post("/api/report/run"),
    onSuccess: (r: any) => { setDate(r.date); qc.invalidateQueries(); },
  });
  const a = status?.auto;
  return (
    <>
      <Card title="Daily model report" right={
        <div className="flex flex-wrap items-center gap-2">
          <select className="rounded-xl border border-line bg-panel2 px-3 py-2 text-sm" value={sel ?? ""} onChange={e => setDate(e.target.value)}>
            {(dates.data || []).map(d => <option key={d.date} value={d.date}>{d.date} close → picks for {d.picks_for}</option>)}
          </select>
          <Button primary onClick={() => run.mutate()} disabled={run.isPending || a?.running}>
            {run.isPending || a?.running ? <Spinner /> : <Zap className="h-4 w-4" />}
            {run.isPending || a?.running ? "Generating (1–3 min)…" : `Generate report for ${status?.next_trading_day ?? "next day"}`}
          </Button>
        </div>
      }>
        <p className="text-sm text-muted">
          Updates by itself every day at <b className="text-text">{a?.auto_at ?? "00:00"}</b>
          {a?.last_run && <> · last generated {a.last_run.replace("T", " ")} ({a.last_run_by})</>}
          {a?.last_error && <span className="text-down"> · {a.last_error}</span>}
        </p>
        {run.error && <div className="mt-3"><ErrorBox error={run.error} /></div>}
      </Card>
      {rep.isLoading || dates.isLoading ? <Loading text="Loading report…" /> : rep.error ? <ErrorBox error={rep.error} /> : rep.data?.date ? <Body rep={rep.data} /> :
        <Card><p className="text-sm text-muted">No report yet — press Generate.</p></Card>}
      <Card title="How the score works (simple)">
        <ol className="mb-5 list-decimal space-y-1.5 pl-5 text-sm">
          <li>Every evening the tool looks at about <b>250 actively traded PSX shares</b>.</li>
          <li>Each share gets <b>points for good signs</b> and loses points for bad signs. The total is its <b>score</b>.</li>
          <li>The <b>3 highest scores</b> become the next day's BUY picks. Shares you own with a very low score get a SELL suggestion.</li>
          <li>Each pick has a plan: buy price a little below the last close, a <b>stop-loss</b> (~8% down) and a <b>target</b> (~20% up).</li>
          <li>Every evening it <b>checks its picks against the average share</b>. Signs that keep working gain points, signs that stop working lose points — that is how it learns.</li>
        </ol>
        <p className="mb-3 text-xs text-muted">Points each sign adds right now — blue adds, red removes, gray is ignored (has not worked reliably):</p>
        {model.data && <DivergingBars items={model.data.map(m => ({ label: m.sign, value: m.points, note: m.points === 0 ? "ignored" : undefined }))} unit=" pts" />}
      </Card>
    </>
  );
}

function Body({ rep }: { rep: any }) {
  const np = rep.next_day_picks || {};
  const picks = [...(np.buys || []), ...(np.sells || [])];
  return (
    <>
      <Card title={`Picks for ${rep.picks_for}`} right={<span className="text-xs text-muted">based on PSX close of {rep.date}</span>}>
        {picks.length === 0 && <p className="text-sm text-muted">No share scored high enough — no buys.</p>}
        <div className="grid gap-4 lg:grid-cols-3">
          {picks.map((e: any) => (
            <div key={e.symbol} className="rounded-2xl border border-line bg-gradient-to-b from-panel2 to-panel p-4">
              <div className="flex items-center gap-2"><Badge a={e.action} /><a href={`#/stock/${e.symbol}`} className="text-lg font-bold hover:text-accent">{e.symbol}</a>
                <div className="flex-1" /><span className="num text-xs text-muted">score {e.score > 0 ? "+" : ""}{fmt(e.score)}</span></div>
              <div className="mt-0.5 text-xs text-muted">{e.sector}</div>
              {e.action === "BUY" && (
                <div className="num mt-3 grid grid-cols-2 gap-2 text-xs">
                  <Mini k="Buy at or below" v={`Rs ${fmt(e.limit)}`} /><Mini k="Quantity" v={e.qty} />
                  <Mini k="Stop-loss" v={`Rs ${fmt(e.stop)}`} c="text-down" /><Mini k="Target" v={`Rs ${fmt(e.target)}`} c="text-up" />
                </div>
              )}
              {e.charges && <p className={`mt-2 rounded-lg px-2.5 py-1.5 text-xs ${e.charges["round_trip_%"] > 1 ? "bg-warn/10 text-warn" : "bg-panel2 text-muted"}`}>💸 {e.charges.note} Break-even Rs {fmt(e.charges.break_even)}.</p>}
              <p className="mt-3 text-sm leading-relaxed">{e.plain}</p>
              <details className="mt-2"><summary className="text-xs text-muted">technical details ▾</summary>
                <ul className="mt-1 list-disc pl-5 text-xs text-muted">{(e.why || []).map((w: string, i: number) => <li key={i}>{w}</li>)}</ul></details>
            </div>
          ))}
        </div>
        {np.watch?.length > 0 && <p className="mt-4 text-xs text-muted">Watch list: {np.watch.map((w: any) => `${w.symbol} (${w.score > 0 ? "+" : ""}${fmt(w.score, 1)})`).join(", ")}</p>}
      </Card>
      <HonestTest />
      <Breakouts />
      {Object.entries(rep.graded || {}).map(([name, g]: [string, any]) => (
        <GradeCard key={name} title={`How did the ${name.replace("_", " ")} picks do?`} made={g.made_on} rows={[...(g.buys || []), ...(g.sells || []), ...(g.picks || [])]} />
      ))}
      {Object.entries(rep.final || {}).map(([made, rows]: [string, any]) => (
        <GradeCard key={made} title="Final 5-day result" made={made} rows={rows || []} />
      ))}
      {rep.lessons && (
        <Card title="🤖 Lessons (AI review)">
          <div className="space-y-1.5 text-sm leading-relaxed" dangerouslySetInnerHTML={{ __html: mdLite(rep.lessons) }} />
        </Card>
      )}
    </>
  );
}

const Mini = ({ k, v, c = "" }: { k: string; v: any; c?: string }) => (
  <div className="rounded-lg bg-bg/40 px-2.5 py-1.5"><div className="text-[10px] uppercase tracking-wider text-muted">{k}</div><div className={`text-sm font-semibold ${c}`}>{v}</div></div>
);

function GradeCard({ title, made, rows }: { title: string; made: string; rows: any[] }) {
  const done = rows.filter(r => r.correct != null);
  return (
    <Card title={title} right={<span className="text-xs text-muted">picks made {made}{done.length ? ` · ${done.filter(r => r.correct).length}/${done.length} beat the average share` : ""}</span>}>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead><tr className="text-left text-xs text-muted">{["", "Action", "Share", "Return", "Average share", "vs average", "Note"].map(h => <th key={h} className="pb-2 pr-3 font-medium">{h}</th>)}</tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i} className="border-t border-line">
                <td className="py-2 pr-3">{r.correct == null ? "⏸️" : r.correct ? "✅" : "❌"}</td>
                <td className="pr-3"><Badge a={r.action} /></td>
                <td className="pr-3 font-semibold">{r.symbol}</td>
                <td className={`num pr-3 ${tone(r["return_%"])}`}>{pct(r["return_%"])}</td>
                <td className="num pr-3">{pct(r["market_%"])}</td>
                <td className={`num pr-3 ${tone(r["excess_%"])}`}>{pct(r["excess_%"])}</td>
                <td className="text-xs text-muted">{[r.result, r.filled === false && "buy price not reached – no trade", r.fill_price && `bought @ ${fmt(r.fill_price)}`, r.stop_hit && "STOP hit", r.target_hit && "TARGET hit", r.window].filter(Boolean).join(" · ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

const esc = (s: string) => s.replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]!));
function mdLite(t: string) {
  return esc(t).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").split(/\n/).map(l => l.trim()).filter(Boolean)
    .map(l => /^[-*•]\s+/.test(l) ? `<li class="ml-5 list-disc">${l.replace(/^[-*•]\s+/, "")}</li>` : `<p>${l}</p>`).join("");
}
