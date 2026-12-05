// Premium touches: animated numbers, ticker tape, Ctrl+K command palette, toast notifications.
import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, CheckCircle2, CornerDownLeft, Info, Search, X } from "lucide-react";
import { api, fmt, WatchStock } from "../api";

// ------------------------------------------------------------------ animated number
export function CountUp({ value, decimals = 0, prefix = "", suffix = "" }: { value: number | null | undefined; decimals?: number; prefix?: string; suffix?: string }) {
  const [shown, setShown] = useState(0);
  const from = useRef(0);
  useEffect(() => {
    if (value == null || isNaN(value)) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) { setShown(value); return; }
    const start = performance.now(), a = from.current, b = value, dur = 700;
    let raf = 0;
    const step = (t: number) => {
      const k = Math.min(1, (t - start) / dur), e = 1 - Math.pow(1 - k, 3);
      setShown(a + (b - a) * e);
      if (k < 1) raf = requestAnimationFrame(step); else from.current = b;
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [value]);
  if (value == null || isNaN(value)) return <>–</>;
  return <>{prefix}{fmt(shown, decimals)}{suffix}</>;
}

// ------------------------------------------------------------------ ticker tape
export function Ticker() {
  const q = useQuery({ queryKey: ["watchlist", 0], queryFn: () => api<{ stocks: WatchStock[] }>("/api/watchlist"), staleTime: 300_000 });
  const lv = useQuery({ queryKey: ["live"], queryFn: () => api("/api/live"), refetchInterval: 15000 });
  const liveFresh = lv.data?.updated_at && Date.now() - new Date(lv.data.updated_at).getTime() < 180_000;
  const liveMap: Record<string, any> = liveFresh ? Object.fromEntries(lv.data.prices.map((p: any) => [p.symbol, p])) : {};
  const items = (q.data?.stocks || []).filter(s => !s.error).map(s => liveMap[s.symbol] ? { ...s, price: liveMap[s.symbol].price, _pct: liveMap[s.symbol].pct } : s);
  if (!items.length) return <div className="h-9 border-b border-line" />;
  const change = (s: WatchStock & { _pct?: number }) => {
    if (s._pct != null) return s._pct;
    const c = s.chart; if (c.length < 2 || c[c.length - 2].close == null) return null;
    return ((c[c.length - 1].close! / c[c.length - 2].close! - 1) * 100);
  };
  const row = items.map(s => {
    const ch = change(s);
    return (
      <a key={s.symbol} href={`#/stock/${s.symbol}`} className="num inline-flex items-center gap-2 text-xs hover:text-accent">
        <b className="font-semibold">{s.symbol}</b><span>{fmt(s.price)}</span>
        <span className={ch == null ? "text-muted" : ch >= 0 ? "text-up" : "text-down"}>{ch == null ? "" : `${ch >= 0 ? "▲" : "▼"} ${fmt(Math.abs(ch))}%`}</span>
      </a>
    );
  });
  return (
    <div className="ticker relative overflow-hidden border-b border-line bg-bg2/40 py-2">
      {liveFresh && <span className="absolute left-0 top-0 z-10 flex h-full items-center bg-bg2 pl-3 pr-2"><span className="rounded bg-up px-1.5 py-0.5 text-[10px] font-bold text-white">LIVE</span></span>}
      <div className="ticker-track">{row}{row}</div>
    </div>
  );
}

// ------------------------------------------------------------------ command palette (Ctrl+K)
const PAGES = [["plan", "Today's plan"], ["watchlist", "Watchlist"], ["report", "Model report"], ["portfolio", "Portfolio"],
  ["stock", "Stock analysis"], ["track", "Track record"], ["bots", "Trading bots"], ["research", "Research desk"], ["settings", "Settings"]];

export function CommandPalette() {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [idx, setIdx] = useState(0);
  const settings = useQuery({ queryKey: ["settings"], queryFn: () => api("/api/settings"), enabled: open });
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setOpen(o => !o); setQ(""); setIdx(0); }
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", k);
    (window as any).openPalette = () => { setOpen(true); setQ(""); setIdx(0); };
    return () => window.removeEventListener("keydown", k);
  }, []);
  const syms: string[] = settings.data ? [...new Set<string>([...settings.data.positions.map((p: any) => p.symbol), ...settings.data.watchlist])] : [];
  const results = useMemo(() => {
    const t = q.trim().toUpperCase();
    const pages = PAGES.filter(([, l]) => l.toUpperCase().includes(t)).map(([id, l]) => ({ kind: "Page", label: l, go: `#/${id}` }));
    const stocks = syms.filter(s => s.includes(t)).map(s => ({ kind: "Stock", label: s, go: `#/stock/${s}` }));
    const typed = t && /^[A-Z0-9]{2,10}$/.test(t) && !syms.includes(t) ? [{ kind: "Stock", label: `Open ${t}`, go: `#/stock/${t}` }] : [];
    return [...stocks, ...typed, ...pages].slice(0, 9);
  }, [q, syms.join()]);
  const choose = (r?: { go: string }) => { if (r) { window.location.hash = r.go.slice(1); setOpen(false); } };
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/50 p-4 pt-[12vh] backdrop-blur-sm" onClick={() => setOpen(false)}>
      <div className="glass toast-in w-full max-w-lg overflow-hidden rounded-2xl shadow-2xl" onClick={e => e.stopPropagation()}>
        <div className="flex items-center gap-3 border-b border-line px-4">
          <Search className="h-4 w-4 text-muted" />
          <input autoFocus value={q} placeholder="Search a stock or page…  (e.g. OGDC, portfolio)"
            onChange={e => { setQ(e.target.value); setIdx(0); }}
            onKeyDown={e => {
              if (e.key === "ArrowDown") { e.preventDefault(); setIdx(i => Math.min(results.length - 1, i + 1)); }
              if (e.key === "ArrowUp") { e.preventDefault(); setIdx(i => Math.max(0, i - 1)); }
              if (e.key === "Enter") choose(results[idx]);
            }}
            className="w-full bg-transparent py-4 text-sm outline-none" />
          <kbd className="rounded border border-line px-1.5 py-0.5 text-[10px] text-muted">ESC</kbd>
        </div>
        <ul className="max-h-80 overflow-y-auto p-2">
          {results.length === 0 && <li className="px-3 py-6 text-center text-sm text-muted">No matches</li>}
          {results.map((r, i) => (
            <li key={r.kind + r.label}>
              <button onMouseEnter={() => setIdx(i)} onClick={() => choose(r)}
                className={`flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-sm transition ${i === idx ? "bg-accent/15 text-text" : "text-muted"}`}>
                <span className="w-12 text-[10px] font-semibold uppercase tracking-wider text-muted">{r.kind}</span>
                <span className="flex-1 font-medium">{r.label}</span>
                {i === idx ? <CornerDownLeft className="h-3.5 w-3.5" /> : <ArrowRight className="h-3.5 w-3.5 opacity-0" />}
              </button>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ toasts
type Toast = { id: number; title: string; body?: string; kind?: "ok" | "info" };
const ToastCtx = createContext<(t: Omit<Toast, "id">) => void>(() => {});
export const useToast = () => useContext(ToastCtx);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [list, setList] = useState<Toast[]>([]);
  const push = useCallback((t: Omit<Toast, "id">) => {
    const id = Date.now() + Math.random();
    setList(l => [...l, { ...t, id }]);
    setTimeout(() => setList(l => l.filter(x => x.id !== id)), 6000);
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="fixed bottom-5 right-5 z-50 flex w-80 flex-col gap-2">
        {list.map(t => (
          <div key={t.id} className="glass toast-in flex items-start gap-3 rounded-xl p-3.5 shadow-2xl">
            {t.kind === "ok" ? <CheckCircle2 className="mt-0.5 h-5 w-5 text-up" /> : <Info className="mt-0.5 h-5 w-5 text-accent" />}
            <div className="flex-1"><div className="text-sm font-semibold">{t.title}</div>{t.body && <div className="mt-0.5 text-xs text-muted">{t.body}</div>}</div>
            <button onClick={() => setList(l => l.filter(x => x.id !== t.id))} className="text-muted hover:text-text"><X className="h-4 w-4" /></button>
          </div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}
