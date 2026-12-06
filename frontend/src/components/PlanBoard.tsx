import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Check, ClipboardCheck, Lightbulb, RotateCcw, Target, Wrench, X, Youtube } from "lucide-react";
import { api, post } from "../api";
import { Button, Card, Pill } from "./ui";
import { useToast } from "./premium";

/** R&D -> plan for the master: learned -> outcome -> which bot/task changes -> approve / reject. */
const PRIO: Record<number, [string, string]> = { 1: ["Do first", "bg-down/15 text-down"], 2: ["Soon", "bg-warn/15 text-warn"], 3: ["Nice to have", "bg-muted/15 text-muted"] };
const STATUS: Record<string, { label: string; kind: "ok" | "bad" | "warn" | "muted" }> = {
  waiting: { label: "waiting for you", kind: "warn" }, approved: { label: "approved — to build", kind: "ok" },
  done: { label: "done ✓", kind: "ok" }, rejected: { label: "rejected", kind: "muted" },
};
const yt = (id: string) => `https://www.youtube.com/watch?v=${id}`;

export function PlanBoard({ videosRead, learnings, onRun }: { videosRead: number; learnings: number; onRun: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQuery({ queryKey: ["plans"], queryFn: () => api("/api/plans"), refetchInterval: 10000 });
  const [filter, setFilter] = useState<string>("waiting");
  const decide = async (id: number, status: string, title: string) => {
    try { await post(`/api/plans/${id}`, { status }); toast({ kind: "info", title: `${STATUS[status].label}`, body: title }); qc.invalidateQueries({ queryKey: ["plans"] }); }
    catch (e) { toast({ kind: "info", title: "Could not save", body: (e as Error).message }); }
  };
  if (!q.data) return <Card><p className="text-sm text-muted">Loading plan…</p></Card>;
  const { suggestions, counts, last_run } = q.data;
  const shown = suggestions.filter((s: any) => filter === "all" || s.status === filter);
  const byBot: Record<string, any[]> = {};
  shown.forEach((s: any) => (byBot[s.bot_title] = byBot[s.bot_title] || []).push(s));

  const Step = ({ n, label, value, sub }: { n: number; label: string; value: any; sub: string }) => (
    <div className="flex-1 rounded-xl border border-line bg-panel2/60 p-3 text-center">
      <div className="text-[11px] uppercase tracking-wide text-muted">{n}. {label}</div>
      <div className="num mt-1 text-2xl font-bold">{value}</div>
      <div className="text-[11px] text-muted">{sub}</div>
    </div>
  );
  const Arrow = () => <ArrowRight className="hidden h-4 w-4 shrink-0 self-center text-muted md:block" />;

  return (
    <>
      <Card title={<span className="flex items-center gap-2"><ClipboardCheck className="h-4 w-4" />From research to action — the flow</span>}
        right={<Button small onClick={onRun}>Make new plan now</Button>}>
        <div className="flex flex-col gap-2 md:flex-row">
          <Step n={1} label="Videos read" value={videosRead} sub="by Reader bot" /><Arrow />
          <Step n={2} label="Learnings" value={learnings} sub="digest + Trade Cast guide" /><Arrow />
          <Step n={3} label="Suggestions" value={suggestions.length} sub="by Planner bot" /><Arrow />
          <Step n={4} label="Your decision" value={counts.waiting} sub="waiting for you" /><Arrow />
          <Step n={5} label="Built" value={`${counts.done}/${counts.approved + counts.done}`} sub="approved → done" />
        </div>
        {last_run?.summary && <p className="mt-4 rounded-xl bg-accent/8 p-3 text-[15px] leading-relaxed"><b className="text-accent">Outcome: </b>{last_run.summary}</p>}
        <p className="mt-2 text-xs text-muted">Nothing changes in any bot by itself. You approve → it gets built and tested → marked done. Unsafe ideas (withdrawals, PIN changes, market orders) are dropped automatically.
          {last_run && <> Last plan: {last_run.created_at?.replace("T", " ").slice(0, 16)}.</>}</p>
      </Card>

      <div className="flex flex-wrap gap-2">
        {[["waiting", `Waiting (${counts.waiting})`], ["approved", `Approved (${counts.approved})`], ["done", `Done (${counts.done})`], ["rejected", `Rejected (${counts.rejected})`], ["all", "All"]].map(([id, label]) => (
          <button key={id} onClick={() => setFilter(id)} className={`rounded-full px-3.5 py-1.5 text-xs font-semibold transition ${filter === id ? "bg-accent text-white" : "border border-line bg-panel2 text-muted hover:text-text"}`}>{label}</button>
        ))}
      </div>

      {!shown.length && <Card><p className="text-sm text-muted">{suggestions.length ? "Nothing in this list." : "No plan yet — the Planner bot makes one when new research arrives, or click \"Make new plan now\"."}</p></Card>}

      {Object.entries(byBot).map(([bot, list]) => (
        <Card key={bot} title={<span className="flex items-center gap-2"><Wrench className="h-4 w-4" />{bot} <span className="text-xs font-normal text-muted">· {list.length} suggestion{list.length > 1 ? "s" : ""}</span></span>}>
          <div className="space-y-3">
            {list.map((s: any) => {
              const [pl, pc] = PRIO[s.priority] || PRIO[3];
              return (
                <div key={s.id} className={`rounded-2xl border border-line bg-panel2/50 p-4 ${s.status === "rejected" ? "opacity-55" : ""}`}>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className={`rounded-md px-2 py-0.5 text-[11px] font-bold ${pc}`}>{pl}</span>
                    <b className="text-[15px]">{s.title}</b>
                    <div className="flex-1" />
                    <Pill kind={s.risk === "high" ? "bad" : s.risk === "medium" ? "warn" : "ok"}>risk {s.risk}</Pill>
                    <Pill>{s.effort} job</Pill>
                    <Pill kind={STATUS[s.status]?.kind}>{STATUS[s.status]?.label}</Pill>
                  </div>
                  <div className="mt-3 grid gap-2 md:grid-cols-3">
                    <div className="rounded-xl bg-panel p-3"><div className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold uppercase text-muted"><Lightbulb className="h-3.5 w-3.5" />What we learned</div><p className="text-sm">{s.learned}</p></div>
                    <div className="rounded-xl bg-panel p-3"><div className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold uppercase text-muted"><Target className="h-3.5 w-3.5" />Outcome for us</div><p className="text-sm">{s.outcome}</p></div>
                    <div className="rounded-xl border border-accent/30 bg-accent/5 p-3"><div className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold uppercase text-accent"><Wrench className="h-3.5 w-3.5" />Change · {s.task}</div><p className="text-sm">{s.change}</p></div>
                  </div>
                  <p className="mt-2 text-sm"><b>Why it helps you:</b> {s.why} {s.benefit && <span className="text-muted">({s.benefit})</span>}</p>
                  <div className="mt-3 flex flex-wrap items-center gap-2">
                    {(s.sources || []).slice(0, 4).map((id: string) => /^[\w-]{11}$/.test(id) &&
                      <a key={id} href={yt(id)} target="_blank" className="inline-flex items-center gap-1 rounded-md border border-line px-2 py-0.5 text-[11px] text-muted hover:text-accent"><Youtube className="h-3 w-3 text-down" />source</a>)}
                    <div className="flex-1" />
                    {s.status === "waiting" && <>
                      <Button small primary onClick={() => decide(s.id, "approved", s.title)}><Check className="h-3.5 w-3.5" />Approve</Button>
                      <Button small onClick={() => decide(s.id, "rejected", s.title)}><X className="h-3.5 w-3.5" />Reject</Button>
                    </>}
                    {s.status === "approved" && <Button small onClick={() => decide(s.id, "done", s.title)}><Check className="h-3.5 w-3.5" />Mark done</Button>}
                    {s.status !== "waiting" && <Button small onClick={() => decide(s.id, "waiting", s.title)}><RotateCcw className="h-3.5 w-3.5" />Undo</Button>}
                  </div>
                </div>
              );
            })}
          </div>
        </Card>
      ))}
    </>
  );
}
