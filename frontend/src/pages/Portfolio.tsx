import { useQuery } from "@tanstack/react-query";
import { api, fmt, pct, tone } from "../api";
import { DivergingBars } from "../components/charts";
import { Badge, Card, ErrorBox, Loading, Stat } from "../components/ui";
import { CountUp } from "../components/premium";

export default function Portfolio(_: any) {
  const q = useQuery({ queryKey: ["portfolio"], queryFn: () => api("/api/portfolio") });
  if (q.isLoading) return <Loading text="Loading your holdings…" />;
  if (q.error) return <ErrorBox error={q.error} />;
  const p = q.data;
  const rows = [...p.rows].sort((a: any, b: any) => (b.value || 0) - (a.value || 0));
  const withCost = rows.filter((r: any) => r.profit_pct != null);
  const sells = rows.filter((r: any) => r.signal === "SELL").length;
  return (
    <>
      <div className="stagger grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Stat label="Portfolio value" value={<CountUp value={p.total} prefix="Rs " />} />
        <Stat label="Shares held" value={rows.length} />
        <Stat label="Sell signals" value={<span className={sells ? "text-down" : ""}>{sells}</span>} accent="var(--down)" />
        <Stat label="Prices as of" value={<span className="text-lg">{p.as_of}</span>} />
      </div>
      <Card title="Holdings">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead><tr className="text-left text-xs text-muted">{["Share", "Qty", "Price", "Value", "Share of portfolio", "Paid", "Profit", "Signal", "In simple words"].map(h => <th key={h} className="pb-2 pr-3 font-medium">{h}</th>)}</tr></thead>
            <tbody>
              {rows.map((r: any) => (
                <tr key={r.symbol} className="border-t border-line align-middle transition hover:bg-panel2/50">
                  <td className="py-2.5 pr-3"><a href={`#/stock/${r.symbol}`} className="font-semibold hover:text-accent">{r.symbol}</a></td>
                  <td className="num pr-3">{r.qty}</td>
                  <td className="num pr-3">{fmt(r.price)}</td>
                  <td className="num pr-3 font-medium">{fmt(r.value, 0)}</td>
                  <td className="w-36 pr-3"><div className="mt-1.5 h-1.5 rounded bg-panel2"><div className="h-1.5 rounded bg-gradient-to-r from-accent to-accent2" style={{ width: `${(r.value / p.total) * 100}%` }} /></div></td>
                  <td className="num pr-3">{r.avg_cost ? fmt(r.avg_cost) : "–"}</td>
                  <td className={`num pr-3 ${tone(r.profit_pct)}`}>{pct(r.profit_pct)}</td>
                  <td className="pr-3"><Badge a={r.signal || "HOLD"} /></td>
                  <td className="text-xs text-muted">{(r.simple || []).join("; ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="mt-3 text-xs text-muted">Fill in what you paid in Settings to see profit/loss and enable stop-loss. Click a share to open its candle chart.</p>
      </Card>
      {withCost.length > 0 && (
        <Card title="Profit / loss by share">
          <DivergingBars items={withCost.map((r: any) => ({ label: r.symbol, value: r.profit_pct }))} unit="%" />
        </Card>
      )}
    </>
  );
}
