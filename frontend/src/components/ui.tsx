import { ReactNode } from "react";
import { Loader2 } from "lucide-react";
import type { Action, Tone } from "../api";

export function Card({ title, right, children, className = "" }: { title?: ReactNode; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`glass glow-card rounded-2xl p-5 fade-in transition-shadow duration-300 hover:shadow-2xl hover:shadow-black/20 ${className}`}>
      {(title || right) && (
        <div className="mb-4 flex flex-wrap items-center gap-3">
          {title && <h2 className="text-[15px] font-semibold tracking-tight">{title}</h2>}
          <div className="flex-1" />
          {right}
        </div>
      )}
      {children}
    </section>
  );
}

export function Stat({ label, value, sub, icon, accent }: { label: ReactNode; value: ReactNode; sub?: ReactNode; icon?: ReactNode; accent?: string }) {
  return (
    <div className="glass glow-card relative overflow-hidden rounded-2xl p-4 fade-in transition-transform duration-300 hover:-translate-y-0.5">
      <div className="absolute inset-x-0 top-0 h-[2px]" style={{ background: accent || "linear-gradient(90deg,var(--accent),var(--accent2))" }} />
      <div className="flex items-center gap-2 text-xs font-medium uppercase tracking-wider text-muted">{icon}{label}</div>
      <div className="num mt-1.5 text-2xl font-semibold tracking-tight">{value}</div>
      {sub && <div className="mt-0.5 text-xs text-muted">{sub}</div>}
    </div>
  );
}

const BADGE: Record<string, string> = {
  BUY: "bg-up/15 text-up ring-up/30",
  SELL: "bg-down/15 text-down ring-down/30",
  AVOID: "bg-down/15 text-down ring-down/30",
  HOLD: "bg-muted/15 text-muted ring-muted/25",
  WATCH: "bg-accent/15 text-accent ring-accent/30",
  "RISK-ON": "bg-up/15 text-up ring-up/30",
  "RISK-OFF": "bg-down/15 text-down ring-down/30",
  NEUTRAL: "bg-muted/15 text-muted ring-muted/25",
  BULLISH: "bg-up/15 text-up ring-up/30",
  BEARISH: "bg-down/15 text-down ring-down/30",
};
export function Badge({ a, children }: { a: Action; children?: ReactNode }) {
  return (
    <span className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-bold tracking-wide ring-1 ${BADGE[a] || BADGE.HOLD}`}>
      {children ?? a}
    </span>
  );
}

export function Pill({ children, kind = "muted" }: { children: ReactNode; kind?: "ok" | "bad" | "warn" | "muted" }) {
  const c = { ok: "bg-up/12 text-up", bad: "bg-down/12 text-down", warn: "bg-warn/12 text-warn", muted: "bg-muted/12 text-muted" }[kind];
  return <span className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-medium ${c}`}>{children}</span>;
}

export function Button({ children, onClick, disabled, primary, small }: { children: ReactNode; onClick?: () => void; disabled?: boolean; primary?: boolean; small?: boolean }) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      className={`inline-flex items-center gap-2 rounded-xl font-medium transition active:scale-[.98] disabled:cursor-not-allowed disabled:opacity-50
        ${small ? "px-3 py-1.5 text-xs" : "px-4 py-2 text-sm"}
        ${primary ? "bg-gradient-to-r from-accent to-accent2 text-white shadow-lg shadow-accent/20 hover:brightness-110" : "border border-line bg-panel2 hover:border-accent/50"}`}
    >
      {children}
    </button>
  );
}

export const Spinner = ({ className = "" }) => <Loader2 className={`h-4 w-4 animate-spin ${className}`} />;

export function Loading({ text = "Loading…" }: { text?: string }) {
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2 text-sm text-muted"><Spinner />{text}</div>
      <div className="grid gap-3 sm:grid-cols-3">{[0, 1, 2].map(i => <div key={i} className="shimmer h-24 rounded-2xl" />)}</div>
    </div>
  );
}

export function ErrorBox({ error }: { error: unknown }) {
  return <div className="rounded-xl border border-down/30 bg-down/10 p-4 text-sm text-down">{(error as Error)?.message || String(error)}</div>;
}

export const ICON: Record<Tone, string> = { "+": "👍", "-": "👎", "0": "ℹ️" };

export function Signs({ reasons, technical }: { reasons: [string, Tone][]; technical?: string[] }) {
  return (
    <details className="group text-sm">
      <summary className="text-xs font-medium text-accent">{reasons.length} signs ▾</summary>
      <ul className="mt-2 space-y-1">{reasons.map(([t, tn], i) => <li key={i}>{ICON[tn]} {t}</li>)}</ul>
      {technical && technical.length > 0 && (
        <details className="mt-2">
          <summary className="text-xs text-muted">technical details ▾</summary>
          <ul className="mt-1 list-disc pl-5 text-xs text-muted">{technical.map((x, i) => <li key={i}>{x}</li>)}</ul>
        </details>
      )}
    </details>
  );
}
