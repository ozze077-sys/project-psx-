// Clickable term: opens a side panel explaining it + what THIS stock's value means.
import { createContext, ReactNode, useContext, useState } from "react";
import { BookOpen, Info, TrendingDown, TrendingUp, X } from "lucide-react";
import { GLOSSARY } from "../glossary";

type Open = { key: string; value?: string; verdict?: string; symbol?: string } | null;
const Ctx = createContext<(o: Open) => void>(() => {});
export const useTerm = () => useContext(Ctx);

export function TermProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState<Open>(null);
  const g = open ? GLOSSARY[open.key] : null;
  return (
    <Ctx.Provider value={setOpen}>
      {children}
      {open && g && (
        <div className="fixed inset-0 z-50 flex justify-end bg-black/40 backdrop-blur-[2px]" onClick={() => setOpen(null)}>
          <aside className="glass toast-in h-full w-full max-w-md overflow-y-auto border-l border-line p-6 shadow-2xl" onClick={e => e.stopPropagation()}>
            <div className="mb-5 flex items-start gap-3">
              <div className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-gradient-to-br from-accent to-accent2"><BookOpen className="h-5 w-5 text-white" /></div>
              <div className="flex-1"><div className="text-xs uppercase tracking-wider text-muted">What does this mean?</div><h3 className="text-lg font-semibold leading-tight">{g.title}</h3></div>
              <button onClick={() => setOpen(null)} className="text-muted hover:text-text"><X className="h-5 w-5" /></button>
            </div>
            {open.value && (
              <div className="mb-5 rounded-2xl border border-accent/40 bg-accent/10 p-4">
                <div className="text-xs font-semibold uppercase tracking-wider text-accent">{open.symbol ? `${open.symbol} right now` : "Right now"}</div>
                <div className="num mt-1 text-2xl font-semibold">{open.value}</div>
                {open.verdict && <p className="mt-1 text-sm">{open.verdict}</p>}
              </div>
            )}
            <Section icon={<Info className="h-4 w-4" />} title="What it is">{g.what}</Section>
            <Section icon={<TrendingUp className="h-4 w-4 text-up" />} title="When it is high">{g.high}</Section>
            <Section icon={<TrendingDown className="h-4 w-4 text-down" />} title="When it is low">{g.low}</Section>
            {g.tip && <div className="mt-4 rounded-xl bg-panel2 p-3 text-sm text-muted">💡 {g.tip}</div>}
          </aside>
        </div>
      )}
    </Ctx.Provider>
  );
}

const Section = ({ icon, title, children }: { icon: ReactNode; title: string; children: ReactNode }) => (
  <div className="mb-4"><div className="mb-1 flex items-center gap-2 text-sm font-semibold">{icon}{title}</div><p className="text-sm leading-relaxed text-muted">{children}</p></div>
);

/** Inline clickable label, e.g. <Term k="pe">P/E</Term> */
export function Term({ k, children, value, verdict, symbol }: { k: string; children: ReactNode; value?: string; verdict?: string; symbol?: string }) {
  const open = useTerm();
  if (!GLOSSARY[k]) return <>{children}</>;
  return (
    <button onClick={() => open({ key: k, value, verdict, symbol })}
      className="inline-flex items-center gap-1 border-b border-dashed border-muted/60 text-left hover:border-accent hover:text-accent" title="Click to learn what this means">
      {children}<Info className="h-3 w-3 opacity-60" />
    </button>
  );
}
