import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, Brain, ClipboardList, LineChart, LogIn, LogOut, RefreshCw, ScrollText, Send, Wallet } from "lucide-react";
import { api, post } from "../api";
import { Button, Card, ErrorBox, Loading, Pill } from "../components/ui";
import { useToast } from "../components/premium";
import { LiveFeed, PriceSources, SessionCard } from "../components/LiveFeed";
import { KeyRack } from "../components/KeyRack";
import { OrdersAndReport } from "../components/Safety";

const ICONS: Record<string, any> = { tradecast: Bot, market: LineChart, ai: Brain, report: ClipboardList };
const STATE: Record<string, string> = { idle: "bg-up", working: "bg-accent animate-pulse", error: "bg-down", starting: "bg-muted" };

export default function Bots(_: any) {
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQuery({ queryKey: ["bots"], queryFn: () => api("/api/bots"), refetchInterval: 2000 });
  const run = async (bot: string, kind: string, payload: any = {}, label = kind) => {
    try { await post("/api/tasks", { bot, kind, payload }); toast({ kind: "info", title: `Task queued: ${label}`, body: `The ${bot} bot will pick it up now.` }); qc.invalidateQueries({ queryKey: ["bots"] }); }
    catch (e) { toast({ kind: "info", title: "Could not queue task", body: (e as Error).message }); }
  };
  if (q.isLoading) return <Loading text="Loading bots…" />;
  if (q.error) return <ErrorBox error={q.error} />;
  const { tasks, session } = q.data;
  const bots = q.data.bots.filter((b: any) => (b.team || "trading") === "trading");
  const events = (q.data.events || []).filter((e: any) => !["scout", "reader", "editor", "planner"].includes(e.bot));
  return (
    <>
      <div className="stagger grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        {bots.map((b: any) => {
          const Icon = ICONS[b.name] || Bot;
          return (
            <div key={b.name} className="glass glow-card rounded-2xl p-4">
              <div className="flex items-center gap-2">
                <div className="grid h-9 w-9 place-items-center rounded-xl bg-gradient-to-br from-accent/30 to-accent2/20"><Icon className="h-4.5 w-4.5 text-accent" /></div>
                <div className="flex-1"><div className="font-semibold">{b.title}</div>
                  <div className="flex items-center gap-1.5 text-xs text-muted"><span className={`h-2 w-2 rounded-full ${STATE[b.state] || "bg-muted"}`} />{b.state}{b.current ? ` · ${b.current}` : ""}</div></div>
              </div>
              <p className="mt-2 text-xs text-muted">{b.job}</p>
              <div className="mt-2 flex gap-3 text-xs"><span className="text-up">✓ {b.done}</span><span className="text-down">✗ {b.failed}</span>{b.last_run && <span className="text-muted">last {b.last_run.slice(11, 16)}</span>}</div>
              {b.last_result && <p className="mt-1 line-clamp-2 text-xs">{b.last_result}</p>}
            </div>
          );
        })}
      </div>

      <div className="grid gap-5 xl:grid-cols-[1.6fr_1fr]">
        <LiveFeed events={events || []} />
        <SessionCard session={session} />
      </div>

      <div className="grid gap-5 lg:grid-cols-2">
        <Card title="Trade Cast bot — tasks">
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => run("tradecast", "start", {}, "Open & log in")}><LogIn className="h-4 w-4" />Open & log in</Button>
            <Button onClick={() => run("tradecast", "balance", {}, "Check balance")}><Wallet className="h-4 w-4" />Check balance</Button>
            <Button onClick={() => run("tradecast", "live", {}, "Read live prices")}><LineChart className="h-4 w-4" />Read live prices</Button>
            <Button onClick={() => run("tradecast", "log", { n: 15 }, "Show log")}><ScrollText className="h-4 w-4" />Show Trade Cast log</Button>
            <Button onClick={() => run("tradecast", "logout", {}, "Log out")}><LogOut className="h-4 w-4" />Log out & close</Button>
          </div>
          <OrderForm onRun={run} />
        </Card>
        <Card title="Other bots — run now">
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => run("market", "refresh", {}, "Refresh market data")}><RefreshCw className="h-4 w-4" />Refresh market data</Button>
            <Button onClick={() => run("ai", "warm", {}, "Prepare AI analysis")}><Brain className="h-4 w-4" />Prepare AI analysis (all)</Button>
            <Button onClick={() => run("report", "run", {}, "Daily report")}><ClipboardList className="h-4 w-4" />Make daily report</Button>
          </div>
          <div className="mt-4"><PriceSources /></div>
          <p className="mt-3 text-xs text-muted">These bots also run by themselves: market data every 15 min (market hours), AI every 4 h, report at the auto-update time. They work at the same time; only the Trade Cast bot is one-at-a-time because there is one Trade Cast window.</p>
        </Card>
      </div>

      <OrdersAndReport orders={q.data.orders || []} reports={q.data.reports || []} />

      <KeyRack compact />

      <Card title="Task history" right={<span className="text-xs text-muted">updates every 2 s</span>}>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead><tr className="text-left text-xs text-muted">{["#", "Bot", "Task", "Status", "Queued", "Took", "Result"].map(h => <th key={h} className="pb-2 pr-3 font-medium">{h}</th>)}</tr></thead>
            <tbody>
              {tasks.map((t: any) => {
                const took = t.started_at && t.finished_at ? Math.round((+new Date(t.finished_at) - +new Date(t.started_at)) / 1000) + "s" : t.status === "running" ? "…" : "";
                return (
                  <tr key={t.id} className="border-t border-line align-top">
                    <td className="py-2 pr-3 text-muted">{t.id}</td><td className="pr-3">{t.bot}</td>
                    <td className="pr-3">{t.kind}{t.kind === "order" ? ` ${t.payload.side} ${t.payload.qty} ${t.payload.symbol} @ ${t.payload.price}${t.payload.send ? " (REAL)" : " (test)"}` : ""}</td>
                    <td className="pr-3"><Pill kind={t.status === "done" ? "ok" : t.status === "failed" ? "bad" : t.status === "running" ? "warn" : "muted"}>{t.status}</Pill></td>
                    <td className="num pr-3 text-xs text-muted">{t.created_at?.slice(11, 19)}</td><td className="num pr-3 text-xs">{took}</td>
                    <td className="whitespace-pre-wrap text-xs">{t.result}</td>
                  </tr>
                );
              })}
              {tasks.length === 0 && <tr><td colSpan={7} className="py-4 text-center text-sm text-muted">No tasks yet</td></tr>}
            </tbody>
          </table>
        </div>
      </Card>
    </>
  );
}

function OrderForm({ onRun }: { onRun: (bot: string, kind: string, payload: any, label: string) => void }) {
  const [f, setF] = useState({ side: "BUY", symbol: "", qty: "1", price: "", real: false });
  const [confirm, setConfirm] = useState("");
  const input = "w-full rounded-xl border border-line bg-panel2 px-3 py-2 text-sm outline-none focus:border-accent";
  const ready = f.symbol && Number(f.qty) > 0 && Number(f.price) > 0 && (!f.real || confirm === "YES");
  const submit = () => {
    onRun("tradecast", "order", { side: f.side, symbol: f.symbol.toUpperCase(), qty: Number(f.qty), price: Number(f.price), send: f.real, confirm: f.real ? confirm : undefined },
      `${f.real ? "REAL" : "Test"} ${f.side} ${f.qty} ${f.symbol.toUpperCase()} @ ${f.price}`);
    setConfirm("");
  };
  return (
    <div className="mt-5 rounded-2xl border border-line bg-panel2/50 p-4">
      <div className="mb-3 text-sm font-semibold">Order task</div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <select className={input} value={f.side} onChange={e => setF({ ...f, side: e.target.value })}><option>BUY</option><option>SELL</option></select>
        <input className={input + " uppercase"} placeholder="Symbol" value={f.symbol} onChange={e => setF({ ...f, symbol: e.target.value })} />
        <input className={input} type="number" placeholder="Qty" value={f.qty} onChange={e => setF({ ...f, qty: e.target.value })} />
        <input className={input} type="number" step="0.01" placeholder="Limit price" value={f.price} onChange={e => setF({ ...f, price: e.target.value })} />
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-4 text-sm">
        <label className="flex items-center gap-2"><input type="radio" checked={!f.real} onChange={() => setF({ ...f, real: false })} />Test fill (nothing sent)</label>
        <label className="flex items-center gap-2 text-down"><input type="radio" checked={f.real} onChange={() => setF({ ...f, real: true })} />REAL order (uses PIN)</label>
      </div>
      {f.real && (
        <div className="mt-3 rounded-xl border border-down/40 bg-down/10 p-3 text-sm">
          This sends a real order to PSX with your money. Type <b>YES</b> to confirm:
          <input className={input + " mt-2"} value={confirm} onChange={e => setConfirm(e.target.value)} placeholder="YES" />
        </div>
      )}
      <div className="mt-3"><Button primary onClick={submit} disabled={!ready}><Send className="h-4 w-4" />{f.real ? "Send real order" : "Run test fill"}</Button></div>
      <p className="mt-2 text-xs text-muted">The stock must be in one of your Trade Cast watch lists. The bot checks the real quantity before sending and reports Trade Cast's own log result.</p>
    </div>
  );
}
