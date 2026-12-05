// Thin typed client for the FastAPI backend (same origin in production, proxied by Vite in dev).

export async function api<T = any>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, init);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error((j as any).detail || r.statusText);
  return j as T;
}
export const post = <T = any>(path: string, body?: unknown) =>
  api<T>(path, {
    method: "POST",
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });

export type Tone = "+" | "-" | "0";
export type Action = "BUY" | "SELL" | "HOLD" | "AVOID" | "WATCH" | string;

export interface Status {
  market_open: boolean; dry_run: boolean; max_order: number; holdings: number;
  latest_report: string | null; next_trading_day: string | null; server_time: string;
  brief_running: boolean;
  auto: { auto_at: string; last_run: string | null; last_run_by: string | null; running: boolean; last_error: string | null };
  changed?: boolean;
  session?: { state: string; label: string; is_open: boolean; until: string; until_what: string; countdown: string };
}

export interface WatchStock {
  symbol: string; price: number; signal: Action; score: number; summary: string;
  reasons: [string, Tone][]; technical: string[]; pe: number | null; ytd_pct: number | null;
  change_1y_pct: number | null; range_52w: string; rsi: number; trend: "Up" | "Down"; held: boolean;
  chart: { date: string; close: number | null; sma20: number | null; sma50: number | null }[];
  error?: string;
}

export interface AIOpinion {
  verdict: string; confidence: number; summary: string; risks: string[];
  agree: boolean | null; cached_at?: string;
  opinions: Record<string, { verdict: string; confidence: number; summary: string; model?: string; seconds?: number } | null>;
}

// ------------------------------------------------------------------ formatting
export const fmt = (n: number | null | undefined, d = 2) =>
  n == null || isNaN(n as number) ? "–" : Number(n).toLocaleString("en-PK", { minimumFractionDigits: d, maximumFractionDigits: d });
export const pct = (v: number | null | undefined) => (v == null ? "–" : `${v > 0 ? "+" : ""}${fmt(v)}%`);
export const tone = (v: number | null | undefined) => (v == null ? "text-muted" : v >= 0 ? "text-up" : "text-down");
export const nextTradingDay = (d: string) => {
  const x = new Date(d + "T12:00:00");
  do x.setDate(x.getDate() + 1); while (x.getDay() === 0 || x.getDay() === 6);
  return x.toISOString().slice(0, 10);
};
