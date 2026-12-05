import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Activity, Clock, Radio } from "lucide-react";
import { api } from "../api";
import { Card, Pill } from "./ui";

const BOT_COLOR: Record<string, string> = {
  tradecast: "text-accent", market: "text-up", ai: "text-accent2", report: "text-warn", system: "text-muted",
  scout: "text-down", reader: "text-accent2", editor: "text-up",
};
const PHASE: Record<string, string> = {
  "pre-open": "Pre-open", break: "Opening match", open: "OPEN trading", "post-close": "Post-close",
};

/** Live, timestamped activity of every bot (newest at the bottom, auto-scrolls). */
export function LiveFeed({ events }: { events: any[] }) {
  const [filter, setFilter] = useState("all");
  const box = useRef<HTMLDivElement>(null);
  const rows = [...events].reverse().filter(e => filter === "all" || e.bot === filter);
  useEffect(() => { if (box.current) box.current.scrollTop = box.current.scrollHeight; }, [rows.length]);
  return (
    <Card title={<span className="flex items-center gap-2"><Radio className="h-4 w-4 text-up" />Live bot activity</span>}
      right={
        <div className="flex gap-1">
          {[...new Set(["all", ...events.map((e: any) => e.bot)])].map(b => (
            <button key={b} onClick={() => setFilter(b)}
              className={`rounded-lg px-2.5 py-1 text-xs font-semibold ${filter === b ? "bg-accent text-white" : "border border-line bg-panel2 text-muted hover:text-text"}`}>{b}</button>
          ))}
        </div>
      }>
      <div ref={box} className="h-80 overflow-y-auto rounded-xl border border-line bg-bg/60 p-3 font-mono text-[12.5px] leading-relaxed">
        {rows.length === 0 && <div className="text-muted">No activity yet — give a bot a task.</div>}
        {rows.map(e => (
          <div key={e.id} className={`fade-in flex gap-3 ${e.level === "error" ? "text-down" : ""}`}>
            <span className="shrink-0 text-muted">{e.ts.slice(0, 10) === new Date().toISOString().slice(0, 10) ? e.ts.slice(11, 19) : e.ts.replace("T", " ").slice(5, 19)}</span>
            <span className={`w-20 shrink-0 font-semibold ${BOT_COLOR[e.bot] || "text-muted"}`}>{e.bot}</span>
            <span className={e.level === "ok" ? "text-up" : ""}>{e.msg}</span>
          </div>
        ))}
      </div>
    </Card>
  );
}

/** PSX trading session with countdown and today's timetable. */
export function SessionCard({ session }: { session: any }) {
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => tick(x => x + 1), 1000); return () => clearInterval(t); }, []);
  if (!session) return null;
  const left = Math.max(0, Math.round((new Date(session.until).getTime() - Date.now()) / 1000));
  const cd = left >= 3600 ? `${Math.floor(left / 3600)}h ${Math.floor(left % 3600 / 60)}m` : `${Math.floor(left / 60)}m ${left % 60}s`;
  const now = new Date().toTimeString().slice(0, 5);
  const kind = session.state === "open" ? "ok" : session.state === "pre-open" || session.state === "break" ? "warn" : "muted";
  return (
    <Card title={<span className="flex items-center gap-2"><Clock className="h-4 w-4" />PSX trading session</span>} right={<Pill kind={kind as any}>{session.label}</Pill>}>
      <div className="num text-3xl font-semibold">{cd}</div>
      <div className="text-sm text-muted">until {session.until_what} · {session.until.replace("T", " ")}</div>
      <div className="mt-4 space-y-1">
        {session.today.length === 0 && <div className="text-sm text-muted">No trading today (weekend).</div>}
        {session.today.map((p: any, i: number) => {
          const active = p.from <= now && now < p.to;
          return (
            <div key={i} className={`flex items-center gap-3 rounded-lg px-3 py-1.5 text-sm ${active ? "bg-accent/15 ring-1 ring-accent/40" : ""}`}>
              <span className="num w-28 text-muted">{p.from} – {p.to}</span>
              <span className={p.phase === "open" ? "font-semibold text-up" : ""}>{PHASE[p.phase] || p.phase}</span>
              {active && <span className="ml-auto text-xs text-accent">now</span>}
            </div>
          );
        })}
      </div>
      <p className="mt-3 text-xs text-muted">Bot sends real orders only during OPEN trading. Pre-open orders can't be cancelled until the opening match. Holidays aren't in the timetable.</p>
    </Card>
  );
}

/** Where prices come from, and how fresh each source is. */
export function PriceSources() {
  const live = useQuery({ queryKey: ["live"], queryFn: () => api("/api/live"), refetchInterval: 15000 });
  const fresh = live.data?.updated_at ? (Date.now() - new Date(live.data.updated_at).getTime()) / 1000 : null;
  return (
    <Card title={<span className="flex items-center gap-2"><Activity className="h-4 w-4" />Price monitoring</span>}>
      <div className="space-y-3 text-sm">
        <Src name="Trade Cast live feed" badge={fresh != null && fresh < 180 ? <Pill kind="ok">LIVE</Pill> : <Pill>idle</Pill>}
          desc={`Real-time prices from your Trade Cast watch lists, read by the Trade Cast bot every 60 s while PSX trades.${live.data?.prices?.length ? ` ${live.data.prices.length} stocks · last read ${live.data.updated_at.replace("T", " ").slice(5, 16)}` : " Not read yet."}`} />
        <Src name="PSX Data Portal" badge={<Pill>15 min</Pill>}
          desc="Company pages (price, P/E, announcements) and the screener, refreshed by the Market bot every 15 min in trading hours." />
        <Src name="PSX daily closing files" badge={<Pill>end of day</Pill>}
          desc="Official open/high/low/close for every share, used for charts, signals, the model and backtests." />
      </div>
    </Card>
  );
}
const Src = ({ name, badge, desc }: { name: string; badge: any; desc: string }) => (
  <div className="rounded-xl border border-line bg-panel2/60 p-3"><div className="flex items-center gap-2 font-semibold">{name}<span className="ml-auto">{badge}</span></div><p className="mt-1 text-xs text-muted">{desc}</p></div>
);
