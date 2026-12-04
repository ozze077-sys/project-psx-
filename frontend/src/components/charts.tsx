import { useEffect, useRef, useState } from "react";
import { createChart, CrosshairMode, IChartApi, LineStyle } from "lightweight-charts";
import { api, fmt, pct } from "../api";
import { Spinner } from "./ui";

const v = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

// ------------------------------------------------------------------ TradingView candlestick chart
export function CandleChart({ symbol, height = 440 }: { symbol: string; height?: number }) {
  const box = useRef<HTMLDivElement>(null);
  const rsiBox = useRef<HTMLDivElement>(null);
  const [legend, setLegend] = useState("");
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let charts: IChartApi[] = [];
    let alive = true;
    setLoading(true); setErr("");
    api(`/api/stock/${encodeURIComponent(symbol)}/candles`).then(d => {
      if (!alive || !box.current || !rsiBox.current) return;
      const up = v("--up"), down = v("--down"), grid = v("--line"), text = v("--muted"), bg = v("--panel");
      const opts = (h: number) => ({
        height: h, autoSize: true,
        layout: { background: { color: "transparent" }, textColor: text, fontFamily: "Inter", fontSize: 11 },
        grid: { vertLines: { color: grid + "80" }, horzLines: { color: grid + "80" } },
        rightPriceScale: { borderColor: grid }, timeScale: { borderColor: grid, rightOffset: 4 },
        crosshair: { mode: CrosshairMode.Normal },
      });
      const chart = createChart(box.current, opts(height));
      const cs = chart.addCandlestickSeries({ upColor: up, downColor: down, wickUpColor: up, wickDownColor: down, borderVisible: false });
      cs.setData(d.candles);
      cs.setMarkers(d.markers.map((m: any) => ({ time: m.time, position: m.position, shape: m.shape, color: m.kind === "buy" ? up : down, text: m.kind === "buy" ? "BUY" : "SELL" })));
      const vol = chart.addHistogramSeries({ priceFormat: { type: "volume" }, priceScaleId: "", lastValueVisible: false, priceLineVisible: false });
      chart.priceScale("").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
      vol.setData(d.volume.map((x: any) => ({ time: x.time, value: x.value, color: (x.up ? up : down) + "55" })));
      const l20 = chart.addLineSeries({ color: v("--s2"), lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
      const l50 = chart.addLineSeries({ color: v("--violet"), lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
      l20.setData(d.sma20); l50.setData(d.sma50);
      const rc = createChart(rsiBox.current, opts(130));
      const rs = rc.addLineSeries({ color: v("--accent"), lineWidth: 2, priceLineVisible: false });
      rs.setData(d.rsi);
      [70, 30].forEach(p => rs.createPriceLine({ price: p, color: text, lineWidth: 1, lineStyle: LineStyle.Dashed, axisLabelVisible: true, title: p === 70 ? "heavy buying" : "heavy selling" }));
      chart.timeScale().fitContent();
      chart.timeScale().subscribeVisibleLogicalRangeChange(r => r && rc.timeScale().setVisibleLogicalRange(r));
      const byT: Record<string, any> = Object.fromEntries(d.candles.map((c: any) => [c.time, c]));
      const mk: Record<string, string> = Object.fromEntries(d.markers.map((m: any) => [m.time, m.text]));
      const last = d.candles[d.candles.length - 1].time;
      const show = (t: string) => {
        const c = byT[t]; if (!c) return;
        const ch = (c.close / c.open - 1) * 100;
        setLegend(`${t}  ·  O ${fmt(c.open)}  H ${fmt(c.high)}  L ${fmt(c.low)}  C ${fmt(c.close)}  (${pct(ch)})${mk[t] ? "  ·  " + mk[t] : ""}`);
      };
      show(last);
      chart.subscribeCrosshairMove(p => show((p.time as string) || last));
      charts = [chart, rc];
      setLoading(false);
      void bg;
    }).catch(e => { setErr(e.message); setLoading(false); });
    return () => { alive = false; charts.forEach(c => c.remove()); };
  }, [symbol, height]);

  return (
    <div>
      <div className="mb-2 flex flex-wrap gap-4 text-xs text-muted">
        <Key c="var(--up)" t="Up day" /><Key c="var(--down)" t="Down day" />
        <Key c="var(--s2)" t="20-day average" line /><Key c="var(--violet)" t="50-day average" line />
        <span>▲ BUY / ▼ SELL = trend turned up / down</span>
      </div>
      <div className="relative">
        <div className="num pointer-events-none absolute left-2 top-2 z-10 rounded-lg border border-line bg-panel/90 px-2.5 py-1 text-xs">{legend}</div>
        {loading && <div className="absolute inset-0 z-10 flex items-center justify-center gap-2 text-sm text-muted"><Spinner />Loading chart…</div>}
        {err && <div className="text-sm text-down">{err}</div>}
        <div ref={box} style={{ height }} />
      </div>
      <div className="mt-3 text-xs text-muted">RSI — above 70 = bought heavily, below 30 = sold heavily</div>
      <div ref={rsiBox} style={{ height: 130 }} />
    </div>
  );
}

const Key = ({ c, t, line }: { c: string; t: string; line?: boolean }) => (
  <span className="inline-flex items-center gap-1.5">
    <i className={line ? "h-[2px] w-4" : "h-2.5 w-2.5 rounded-sm"} style={{ background: c }} />{t}
  </span>
);

// ------------------------------------------------------------------ small line chart with hover
export function Sparkline({ rows, height = 150 }: { rows: { date: string; close: number | null; sma20: number | null; sma50: number | null }[]; height?: number }) {
  const [hover, setHover] = useState<number | null>(null);
  const W = 600, H = height, P = { l: 4, r: 4, t: 8, b: 8 };
  const series = [
    { k: "close" as const, c: "var(--accent)", w: 2.2, label: "Price" },
    { k: "sma20" as const, c: "var(--s2)", w: 1.5, label: "20-day avg" },
    { k: "sma50" as const, c: "var(--violet)", w: 1.5, label: "50-day avg" },
  ];
  const vals = rows.flatMap(r => series.map(s => r[s.k])).filter((x): x is number => x != null);
  if (!vals.length) return null;
  const lo = Math.min(...vals), hi = Math.max(...vals), n = rows.length;
  const X = (i: number) => P.l + (i / (n - 1)) * (W - P.l - P.r);
  const Y = (y: number) => P.t + (1 - (y - lo) / (hi - lo || 1)) * (H - P.t - P.b);
  const path = (k: "close" | "sma20" | "sma50") => {
    let d = "", gap = true;
    rows.forEach((r, i) => { const y = r[k]; if (y == null) { gap = true; return; } d += `${gap ? "M" : "L"}${X(i).toFixed(1)},${Y(y).toFixed(1)}`; gap = false; });
    return d;
  };
  const up = (rows[n - 1].close ?? 0) >= (rows[0].close ?? 0);
  return (
    <div className="relative">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full" style={{ height }} preserveAspectRatio="none"
        onMouseMove={e => { const b = (e.currentTarget as SVGElement).getBoundingClientRect(); setHover(Math.max(0, Math.min(n - 1, Math.round(((e.clientX - b.left) / b.width) * (n - 1))))); }}
        onMouseLeave={() => setHover(null)}>
        <defs>
          <linearGradient id="spark" x1="0" x2="0" y1="0" y2="1">
            <stop offset="0" stopColor={up ? "var(--up)" : "var(--down)"} stopOpacity=".22" />
            <stop offset="1" stopColor={up ? "var(--up)" : "var(--down)"} stopOpacity="0" />
          </linearGradient>
        </defs>
        <path d={`${path("close")}L${X(n - 1)},${H}L${X(0)},${H}Z`} fill="url(#spark)" />
        {series.slice().reverse().map(s => <path key={s.k} d={path(s.k)} fill="none" stroke={s.c} strokeWidth={s.w} vectorEffect="non-scaling-stroke" strokeLinejoin="round" />)}
        {hover != null && <line x1={X(hover)} x2={X(hover)} y1={0} y2={H} stroke="var(--muted)" strokeDasharray="3 3" vectorEffect="non-scaling-stroke" />}
      </svg>
      {hover != null && (
        <div className="num pointer-events-none absolute top-1 rounded-lg border border-line bg-panel px-2 py-1 text-[11px] shadow-xl"
          style={{ left: `min(${(X(hover) / W) * 100}%, calc(100% - 130px))` }}>
          <div className="font-semibold">{rows[hover].date}</div>
          {series.map(s => <div key={s.k}><i className="mr-1 inline-block h-2 w-2 rounded-full" style={{ background: s.c }} />{s.label}: {fmt(rows[hover][s.k])}</div>)}
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ two-sided bars (blue + / red -)
export function DivergingBars({ items, unit = "" }: { items: { label: string; value: number; note?: string }[]; unit?: string }) {
  const m = Math.max(...items.map(d => Math.abs(d.value)), 0.0001);
  return (
    <div className="space-y-1.5">
      {items.map((d, i) => {
        const w = (Math.abs(d.value) / m) * 50;
        const color = d.value > 0 ? "var(--accent)" : d.value < 0 ? "var(--down)" : "var(--muted)";
        return (
          <div key={i} className="group grid grid-cols-[minmax(120px,38%)_1fr_64px] items-center gap-3 text-sm" title={`${d.label}: ${d.value > 0 ? "+" : ""}${fmt(d.value)}${unit}${d.note ? " · " + d.note : ""}`}>
            <span className="truncate text-right text-[13px]">{d.label}</span>
            <div className="relative h-4 rounded bg-panel2">
              <div className="absolute inset-y-0 left-1/2 w-px bg-muted/40" />
              <div className="absolute inset-y-[2px] rounded transition-all group-hover:brightness-125"
                style={{ background: color, width: `${Math.max(w, 0.6)}%`, left: d.value >= 0 ? "50%" : `${50 - w}%` }} />
            </div>
            <span className="num text-xs text-muted">{d.value > 0 ? "+" : ""}{fmt(d.value)}{unit}</span>
          </div>
        );
      })}
    </div>
  );
}
