import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Activity, BarChart3, Brain, Briefcase, CandlestickChart, ClipboardList, Eye, Moon, Search, Settings as Cog, Sun, Trophy } from "lucide-react";
import { fmt, Status } from "./api";
import { Pill } from "./components/ui";
import { CommandPalette, Ticker, useToast } from "./components/premium";
import Plan from "./pages/Plan";
import Watchlist from "./pages/Watchlist";
import Report from "./pages/Report";
import Portfolio from "./pages/Portfolio";
import Stock from "./pages/Stock";
import Track from "./pages/Track";
import Settings from "./pages/Settings";

const PAGES = [
  { id: "plan", label: "Today's plan", icon: ClipboardList },
  { id: "watchlist", label: "Watchlist", icon: Eye },
  { id: "report", label: "Model report", icon: Brain },
  { id: "portfolio", label: "Portfolio", icon: Briefcase },
  { id: "stock", label: "Stock analysis", icon: CandlestickChart },
  { id: "track", label: "Track record", icon: Trophy },
  { id: "settings", label: "Settings", icon: Cog },
] as const;

function useHashRoute() {
  const read = () => (window.location.hash.replace(/^#\/?/, "") || "plan").split("/");
  const [route, setRoute] = useState(read());
  useEffect(() => { const f = () => setRoute(read()); window.addEventListener("hashchange", f); return () => window.removeEventListener("hashchange", f); }, []);
  return route;
}
export const go = (path: string) => { window.location.hash = "/" + path; };

function useLiveStatus() {
  const [status, setStatus] = useState<Status | null>(null);
  const [live, setLive] = useState(false);
  const qc = useQueryClient();
  const toast = useToast();
  useEffect(() => {
    const es = new EventSource("/api/events");
    let first = true;
    let prev: Status | null = null;
    es.onmessage = ev => {
      const s: Status = JSON.parse(ev.data);
      setLive(true); setStatus(s);
      if (!first && s.changed) {
        qc.invalidateQueries();   // a report / brief finished -> refresh everything
        if (prev?.auto.running && !s.auto.running) toast({ kind: "ok", title: "Daily report ready", body: `Picks for ${s.next_trading_day} are in Model report.` });
        else if (prev?.brief_running && !s.brief_running) toast({ kind: "ok", title: "Morning brief updated", body: "Today's plan has fresh news and picks." });
        else if (prev && s.latest_report !== prev.latest_report) toast({ kind: "info", title: "New report available", body: `Report for ${s.latest_report} close.` });
      }
      prev = s;
      first = false;
    };
    es.onerror = () => setLive(false);
    return () => es.close();
  }, [qc]);
  return { status, live };
}

export default function App() {
  const [page, param] = useHashRoute();
  const { status, live } = useLiveStatus();
  const [light, setLight] = useState(() => { try { return localStorage.getItem("theme") === "light"; } catch { return false; } });
  useEffect(() => {
    document.documentElement.classList.toggle("light", light);
    try { localStorage.setItem("theme", light ? "light" : "dark"); } catch { /* private mode */ }
  }, [light]);

  const Page = { plan: Plan, watchlist: Watchlist, report: Report, portfolio: Portfolio, stock: Stock, track: Track, settings: Settings }[page] || Plan;

  return (
    <div className="flex min-h-full">
      {/* sidebar */}
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 flex-col border-r border-line bg-bg2/60 p-4 backdrop-blur md:flex">
        <div className="mb-8 flex items-center gap-2.5 px-2">
          <div className="grid h-9 w-9 place-items-center rounded-xl bg-gradient-to-br from-accent to-accent2 shadow-lg shadow-accent/30">
            <BarChart3 className="h-5 w-5 text-white" />
          </div>
          <div>
            <div className="text-[15px] font-bold tracking-tight">PSX Assistant</div>
            <div className="text-[11px] text-muted">AI trading desk</div>
          </div>
        </div>
        <nav className="space-y-1">
          {PAGES.map(p => (
            <a key={p.id} href={`#/${p.id}`}
              className={`relative flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium transition-all duration-300
                ${page === p.id ? "bg-gradient-to-r from-accent/20 to-accent2/10 text-text ring-1 ring-accent/30" : "text-muted hover:translate-x-0.5 hover:bg-panel2 hover:text-text"}`}>
              <span className={`absolute left-0 top-1/2 h-5 w-[3px] -translate-y-1/2 rounded-r-full bg-gradient-to-b from-accent to-accent2 transition-all duration-300 ${page === p.id ? "opacity-100" : "opacity-0"}`} />
              <p.icon className={`h-4 w-4 transition ${page === p.id ? "text-accent" : ""}`} />{p.label}
            </a>
          ))}
        </nav>
        <div className="mt-auto space-y-2 rounded-xl border border-line bg-panel/60 p-3 text-xs text-muted">
          <div className="flex items-center gap-2"><span className={`h-2 w-2 rounded-full ${live ? "pulse-dot bg-up" : "bg-muted"}`} />{live ? "Live" : "Reconnecting…"}{status && ` · ${status.server_time.slice(11, 16)}`}</div>
          {status?.auto.running && <div className="text-accent">Generating report…</div>}
          {status?.brief_running && <div className="text-accent">Running brief…</div>}
          <div>Auto-update {status?.auto.auto_at ?? "00:00"}</div>
          <a className="block text-accent hover:underline" href="/docs" target="_blank">API docs ↗</a>
        </div>
      </aside>

      <div className="min-w-0 flex-1">
        {/* top bar */}
        <header className="sticky top-0 z-20 flex flex-wrap items-center gap-2 border-b border-line bg-bg/70 px-5 py-3 backdrop-blur-xl">
          <div className="text-lg font-semibold tracking-tight md:hidden">PSX Assistant</div>
          <h1 className="hidden text-lg font-semibold tracking-tight md:block">{PAGES.find(p => p.id === page)?.label}</h1>
          <button onClick={() => (window as any).openPalette?.()}
            className="ml-2 hidden items-center gap-2 rounded-xl border border-line bg-panel2/70 px-3 py-1.5 text-xs text-muted transition hover:border-accent/50 hover:text-text sm:flex">
            <Search className="h-3.5 w-3.5" />Search stock or page<kbd className="ml-4 rounded border border-line px-1.5 py-0.5 text-[10px]">Ctrl K</kbd>
          </button>
          <div className="flex-1" />
          {status && <>
            <Pill kind={status.market_open ? "ok" : "muted"}><Activity className="h-3 w-3" />{status.market_open ? "Market open" : "Market closed"}</Pill>
            <Pill kind={status.dry_run ? "warn" : "bad"}>{status.dry_run ? "Test mode" : "LIVE trading"}</Pill>
            <Pill>Max/order Rs {fmt(status.max_order, 0)}</Pill>
            <Pill>{status.holdings} holdings</Pill>
          </>}
          <button onClick={() => setLight(!light)} className="grid h-8 w-8 place-items-center rounded-lg border border-line bg-panel2 text-muted hover:text-text" aria-label="Toggle theme">
            {light ? <Moon className="h-4 w-4" /> : <Sun className="h-4 w-4" />}
          </button>
        </header>
        {/* mobile nav */}
        <nav className="flex gap-1 overflow-x-auto border-b border-line px-3 py-2 md:hidden">
          {PAGES.map(p => (
            <a key={p.id} href={`#/${p.id}`} className={`flex shrink-0 items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs ${page === p.id ? "bg-accent/20 text-text" : "text-muted"}`}>
              <p.icon className="h-3.5 w-3.5" />{p.label}
            </a>
          ))}
        </nav>
        <Ticker />
        <main key={page + (param || "")} className="page-enter mx-auto max-w-7xl space-y-5 p-4 md:p-6">
          <Page param={param} status={status} />
        </main>
        <CommandPalette />
      </div>
    </div>
  );
}
