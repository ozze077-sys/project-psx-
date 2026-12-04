import { useQuery } from "@tanstack/react-query";
import { api, fmt, pct, tone } from "../api";
import { DivergingBars } from "../components/charts";
import { Card, ErrorBox, Loading, Stat } from "../components/ui";
import { CountUp } from "../components/premium";

export default function Track(_: any) {
  const q = useQuery({ queryKey: ["track"], queryFn: () => api("/api/track-record") });
  if (q.isLoading) return <Loading text="Loading track record…" />;
  if (q.error) return <ErrorBox error={q.error} />;
  const p: any[] = q.data.picks, bt = q.data.backtest || {};
  const o = bt.old_rules_on_test || {}, n = bt.learned_on_test || {};
  const avg = p.length ? p.reduce((a, x) => a + (x.return_pct || 0), 0) / p.length : null;
  return (
    <>
      {p.length ? (
        <>
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-3">
            <Stat label="Finished picks" value={<CountUp value={p.length} />} />
            <Stat label="Beat the average share" value={`${fmt((p.filter(x => x.correct).length / p.length) * 100, 0)}%`} accent="var(--up)" />
            <Stat label="Average return per pick" value={<span className={tone(avg)}>{pct(avg)}</span>} />
          </div>
          <Card title="Each finished pick vs the average share">
            <DivergingBars items={p.map(x => ({ label: `${x.made_on} ${x.symbol}`, value: x.excess_pct, note: x.correct ? "beat the average" : "did worse" }))} unit="%" />
          </Card>
        </>
      ) : (
        <Card title="Live track record"><p className="text-sm text-muted">No finished picks yet. Each pick is judged after 5 trading days, so real results appear about a week after the daily reports start.</p></Card>
      )}
      <Card title="2-year test (days the model had never seen)">
        <div className="grid gap-4 sm:grid-cols-2">
          {[["Old rules", o], ["Learned model", n]].map(([name, s]: any) => (
            <div key={name} className={`rounded-2xl border p-4 ${name === "Learned model" ? "border-accent/40 bg-accent/5" : "border-line"}`}>
              <div className="mb-3 text-sm font-semibold">{name}</div>
              <Row k="Better than the average share (per pick)" v={<span className={tone(s["avg_excess_%"])}>{pct(s["avg_excess_%"])}</span>} />
              <Row k="Picks that made money" v={`${fmt(s["win_rate_%"], 0)}%`} />
              <Row k="Picks that beat the average share" v={`${fmt(s["beat_market_%"], 0)}%`} />
              <Row k="Average return per pick" v={<span className={tone(s["avg_return_%"])}>{pct(s["avg_return_%"])}</span>} />
            </div>
          ))}
        </div>
        <p className="mt-3 text-xs text-muted">From {bt.test_period_start}: buy at next day's open, hold 5 days. Trading costs (~0.3–0.5%) not deducted; one test period can include luck.</p>
      </Card>
    </>
  );
}

const Row = ({ k, v }: { k: string; v: any }) => (
  <div className="num flex justify-between gap-3 border-t border-line py-2 text-sm first:border-0"><span className="text-muted">{k}</span><span className="font-semibold">{v}</span></div>
);
