import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Save, Trash2 } from "lucide-react";
import { api, post } from "../api";
import { Button, Card, ErrorBox, Loading, Spinner } from "../components/ui";
import { AIProviders } from "../components/AIProviders";
import { KeyRack } from "../components/KeyRack";

type Pos = { symbol: string; qty: number | string; avg_cost: number | string | null };

export default function Settings(_: any) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["settings"], queryFn: () => api("/api/settings") });
  const db = useQuery({ queryKey: ["db"], queryFn: () => api("/api/db") });
  const [f, setF] = useState<any>(null);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (q.data) setF({ ...q.data, watchlistText: q.data.watchlist.join(", ") }); }, [q.data]);
  if (q.isLoading || !f) return <Loading text="Loading settings…" />;
  if (q.error) return <ErrorBox error={q.error} />;
  const set = (k: string, v: any) => setF({ ...f, [k]: v });
  const setPos = (i: number, k: keyof Pos, v: any) => set("positions", f.positions.map((p: Pos, j: number) => (j === i ? { ...p, [k]: v } : p)));
  const save = async () => {
    setBusy(true); setMsg("");
    try {
      await post("/api/settings", {
        max_order_value_pkr: Number(f.max_order_value_pkr), max_new_buys: Number(f.max_new_buys),
        dashboard_refresh_at: f.dashboard_refresh_at, watchlist: f.watchlistText.split(","), policy_rate: f.policy_rate,
        positions: f.positions.map((p: Pos) => ({ symbol: p.symbol, qty: Number(p.qty) || 0, avg_cost: p.avg_cost === "" || p.avg_cost == null ? null : Number(p.avg_cost) })),
      });
      setMsg("Saved ✓"); qc.invalidateQueries();
    } catch (e) { setMsg((e as Error).message); }
    setBusy(false);
  };
  const input = "w-full rounded-xl border border-line bg-panel2 px-3 py-2 text-sm outline-none focus:border-accent";
  return (
    <>
      <Card title="Trading settings" right={<span className="text-xs text-muted">saved in settings.yaml on the server</span>}>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Field label="Max money per order (Rs)"><input type="number" className={input} value={f.max_order_value_pkr} onChange={e => set("max_order_value_pkr", e.target.value)} /></Field>
          <Field label="Max buys per day"><input type="number" className={input} value={f.max_new_buys} onChange={e => set("max_new_buys", e.target.value)} /></Field>
          <Field label="SBP policy rate (%) — check sbp.org.pk"><input type="number" step="0.25" className={input} placeholder="e.g. 11" value={f.policy_rate ?? ""} onChange={e => set("policy_rate", e.target.value)} /></Field>
          <Field label="Daily report auto-update (24h)"><input className={input} value={f.dashboard_refresh_at} onChange={e => set("dashboard_refresh_at", e.target.value)} /></Field>
        </div>
        <div className="mt-4"><Field label="Watchlist (comma separated)"><input className={input} value={f.watchlistText} onChange={e => set("watchlistText", e.target.value)} /></Field></div>
      </Card>
      <Card title="Holdings" right={<Button small onClick={() => set("positions", [...f.positions, { symbol: "", qty: "", avg_cost: "" }])}><Plus className="h-3.5 w-3.5" />Add share</Button>}>
        <p className="mb-3 text-xs text-muted">Fill "Paid" (your average buy price per share) to see profit/loss and enable stop-loss.</p>
        <div className="space-y-2">
          <div className="grid grid-cols-[1fr_1fr_1fr_40px] gap-2 text-xs text-muted"><span>Share</span><span>Qty</span><span>Paid (Rs/share)</span><span /></div>
          {f.positions.map((p: Pos, i: number) => (
            <div key={i} className="grid grid-cols-[1fr_1fr_1fr_40px] gap-2">
              <input className={input + " uppercase"} value={p.symbol} onChange={e => setPos(i, "symbol", e.target.value)} />
              <input type="number" className={input} value={p.qty} onChange={e => setPos(i, "qty", e.target.value)} />
              <input type="number" step="0.01" className={input} placeholder="price you paid" value={p.avg_cost ?? ""} onChange={e => setPos(i, "avg_cost", e.target.value)} />
              <button className="grid place-items-center rounded-xl border border-line text-muted hover:border-down hover:text-down" onClick={() => set("positions", f.positions.filter((_: Pos, j: number) => j !== i))}><Trash2 className="h-4 w-4" /></button>
            </div>
          ))}
        </div>
        <div className="mt-5 flex items-center gap-3">
          <div className="flex-1" /><span className="text-sm text-muted">{msg}</span>
          <Button primary onClick={save} disabled={busy}>{busy ? <Spinner /> : <Save className="h-4 w-4" />}Save</Button>
        </div>
      </Card>
      <KeyRack />
      <AIProviders />
      {db.data && (
        <Card title="Local database (SQLite)">
          <div className="num grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
            <Info k="Price rows" v={db.data.prices.toLocaleString()} /><Info k="Trading days" v={db.data.days} />
            <Info k="Saved quotes" v={db.data.quotes} /><Info k="Saved AI answers" v={db.data.ai_answers} />
            <Info k="Latest day" v={db.data.latest_day} /><Info k="Size" v={`${db.data.size_mb} MB`} />
          </div>
        </Card>
      )}
    </>
  );
}

const Field = ({ label, children }: { label: string; children: any }) => (
  <label className="block"><span className="mb-1.5 block text-xs font-medium text-muted">{label}</span>{children}</label>
);
const Info = ({ k, v }: { k: string; v: any }) => (
  <div className="rounded-xl border border-line bg-panel2 px-3 py-2"><div className="text-[11px] text-muted">{k}</div><div className="font-semibold">{v}</div></div>
);
