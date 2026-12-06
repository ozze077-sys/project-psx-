import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, BookOpen, Clapperboard, ClipboardCheck, Compass, FlaskConical, Keyboard, MonitorCog, Newspaper, Pause, PenLine, Play, Search, ShieldCheck, Youtube } from "lucide-react";
import { api, post } from "../api";
import { Badge, Button, Card, ErrorBox, Loading, Pill } from "../components/ui";
import { LiveFeed } from "../components/LiveFeed";
import { useToast } from "../components/premium";
import { PlanBoard } from "../components/PlanBoard";
import { QualityBoard } from "../components/QualityBoard";

const yt = (id: string) => `https://www.youtube.com/watch?v=${id}`;
const SENT: Record<string, string> = { positive: "BUY", negative: "SELL", neutral: "HOLD" };

export default function Research(_: any) {
  const qc = useQueryClient();
  const toast = useToast();
  const [tab, setTab] = useState<"plan" | "qa" | "news" | "rnd" | "guide" | "videos">("plan");
  const q = useQuery({ queryKey: ["research"], queryFn: () => api("/api/research"), refetchInterval: 5000 });
  const run = async (bot: string, kind: string, label: string, payload: any = {}) => {
    try { await post("/api/tasks", { bot, kind, payload }); toast({ kind: "info", title: label, body: `The ${bot} bot is on it.` }); qc.invalidateQueries({ queryKey: ["research"] }); }
    catch (e) { toast({ kind: "info", title: "Could not start", body: (e as Error).message }); }
  };
  const pause = async (bot: string, paused: boolean) => {
    try {
      await post("/api/bots/pause", { bot, paused });
      toast({ kind: "info", title: paused ? "Paused" : "Resumed",
        body: paused ? "It finishes the step it is on (the reader stops after the current video), then waits." : "Back to work." });
      qc.invalidateQueries({ queryKey: ["research"] });
    } catch (e) { toast({ kind: "info", title: "Could not change", body: (e as Error).message }); }
  };
  if (q.isLoading) return <Loading text="Loading research desk…" />;
  if (q.error) return <ErrorBox error={q.error} />;
  const { digest: d, videos, bots, events } = q.data;
  const guide = q.data.guides?.tradecast;
  const vmap: Record<string, any> = Object.fromEntries(videos.map((v: any) => [v.id, v]));
  const Sources = ({ ids }: { ids?: string[] }) => !ids?.length ? null : (
    <div className="mt-1.5 flex flex-wrap gap-1.5">{ids.map(id => (
      <a key={id} href={yt(id)} target="_blank" className="inline-flex items-center gap-1 rounded-md border border-line bg-panel2 px-2 py-0.5 text-[11px] text-muted hover:text-accent">
        <Youtube className="h-3 w-3 text-down" />{vmap[id]?.channel || id}</a>))}</div>
  );
  const read = videos.filter((v: any) => v.status === "read").length;
  const queued = videos.filter((v: any) => v.status === "new").length;

  const allPaused = bots.length > 0 && bots.every((b: any) => b.paused);
  const somePaused = bots.some((b: any) => b.paused);
  return (
    <>
      <div className={`flex flex-wrap items-center gap-3 rounded-2xl border p-3 ${allPaused ? "border-warn/40 bg-warn/8" : "border-line bg-panel2/60"}`}>
        <span className={`h-2.5 w-2.5 rounded-full ${allPaused ? "bg-warn" : "animate-pulse bg-up"}`} />
        <span className="text-sm font-semibold">{allPaused ? "R&D team is paused" : somePaused ? "R&D team running (some bots paused)" : "R&D team is running"}</span>
        <span className="text-xs text-muted">Pausing stops YouTube reading and AI use by the research bots. Trading bots are not affected.</span>
        <div className="flex-1" />
        {allPaused
          ? <Button small primary onClick={() => pause("research", false)}><Play className="h-3.5 w-3.5" /> Resume all R&D</Button>
          : <Button small onClick={() => pause("research", true)}><Pause className="h-3.5 w-3.5" /> Pause all R&D</Button>}
      </div>

      <div className="stagger grid gap-4 md:grid-cols-3 xl:grid-cols-5">
        {[["scout", Search, "scout", "Find new videos"], ["reader", BookOpen, "read", "Read pending videos"], ["editor", PenLine, "digest", "Write digest now"], ["planner", Compass, "plan", "Make plan now"], ["supervisor", ShieldCheck, "check", "Check notes now"]].map(([name, Icon, kind, label]: any) => {
          const b = bots.find((x: any) => x.name === name) || {};
          return (
            <div key={name} className="glass glow-card rounded-2xl p-4">
              <div className="flex items-center gap-2">
                <div className="grid h-9 w-9 place-items-center rounded-xl bg-gradient-to-br from-accent2/30 to-accent/20"><Icon className="h-4 w-4 text-accent2" /></div>
                <div className="flex-1"><div className="font-semibold">{b.title || name}</div>
                  <div className="flex items-center gap-1.5 text-xs text-muted"><span className={`h-2 w-2 rounded-full ${b.paused ? "bg-warn" : b.state === "working" ? "animate-pulse bg-accent" : b.state === "error" ? "bg-down" : "bg-up"}`} />{b.paused && b.state === "working" ? "stopping after this step" : b.state}{b.current ? ` · ${b.current}` : ""}</div></div>
              </div>
              <p className="mt-2 text-xs text-muted">{b.job}</p>
              {b.last_result && <p className="mt-1 line-clamp-2 text-xs">{b.last_result}</p>}
              <div className="mt-3 flex flex-wrap gap-2">
                <Button small disabled={b.paused} onClick={() => run(name, kind, label)}>{label}</Button>
                {b.paused
                  ? <Button small primary onClick={() => pause(name, false)}><Play className="h-3.5 w-3.5" /> Resume</Button>
                  : <Button small onClick={() => pause(name, true)}><Pause className="h-3.5 w-3.5" /> Pause</Button>}
              </div>
            </div>
          );
        })}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {[["plan", ClipboardCheck, "Plan for master"], ["qa", ShieldCheck, `Quality check (${q.data.quality?.checked ?? 0})`], ["news", Newspaper, "News — what's going on"], ["rnd", FlaskConical, "Technical & R&D"], ["guide", MonitorCog, "Trade Cast know-how"], ["videos", Clapperboard, `Video library (${read} read, ${queued} queued)`]].map(([id, Icon, label]: any) => (
          <button key={id} onClick={() => setTab(id)}
            className={`flex items-center gap-2 rounded-xl px-4 py-2 text-sm font-semibold transition ${tab === id ? "bg-gradient-to-r from-accent to-accent2 text-white shadow-lg shadow-accent/20" : "border border-line bg-panel2 text-muted hover:text-text"}`}>
            <Icon className="h-4 w-4" />{label}</button>
        ))}
        <div className="flex-1" />
        {d && <span className="text-xs text-muted">digest written {d.created_at?.replace("T", " ").slice(0, 16)} from {d.based_on} videos</span>}
      </div>

      {tab === "plan" && <PlanBoard videosRead={read} learnings={(d?.rnd?.learnings?.length || 0) + (d?.rnd?.ideas_to_test?.length || 0) + (guide?.bot_recommendations?.length || 0) + (guide?.rules_and_limits?.length || 0)}
        onRun={() => run("planner", "plan", "Make plan now")} />}

      {tab === "qa" && <QualityBoard q={q.data.quality} />}

      {tab === "guide" && (guide ? <GuideView g={guide} Sources={Sources} /> : <Card><p className="text-sm text-muted">No Trade Cast guide yet.</p></Card>)}

      {!d && (tab === "news" || tab === "rnd") && <Card><p className="text-sm text-muted">No digest yet. Click <b>Find new videos</b>, then <b>Read pending videos</b>, then <b>Write digest now</b> — or wait, the bots do it by themselves.</p></Card>}

      {d && tab === "news" && (
        <>
          <Card title={<span className="flex items-center gap-2"><Newspaper className="h-4 w-4" />What's going on</span>}>
            <p className="text-[15px] leading-relaxed">{d.news.overview}</p>
          </Card>
          <div className="stagger grid gap-4 lg:grid-cols-2">
            {d.news.items.map((it: any, i: number) => (
              <div key={i} className="glass glow-card rounded-2xl p-4">
                <div className="flex items-start gap-2"><Badge a={SENT[it.sentiment] || "HOLD"}>{it.sentiment}</Badge>
                  <div className="flex-1 font-semibold leading-snug">{it.headline}</div><Pill>{it.confidence}</Pill></div>
                <p className="mt-2 text-sm text-muted">{it.detail}</p>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {(it.stocks || []).map((s: string) => <a key={s} href={`#/stock/${s}`} className="rounded-md bg-accent/15 px-2 py-0.5 text-xs font-semibold text-accent hover:underline">{s}</a>)}
                  {(it.sectors || []).map((s: string) => <span key={s} className="rounded-md bg-panel2 px-2 py-0.5 text-xs text-muted">{s}</span>)}
                </div>
                <Sources ids={it.sources} />
              </div>
            ))}
          </div>
          {d.stocks_buzz?.length > 0 && (
            <Card title="Stocks the channels are talking about">
              <div className="grid gap-2 md:grid-cols-2">{d.stocks_buzz.map((s: any, i: number) => (
                <div key={i} className="flex gap-3 rounded-xl border border-line bg-panel2/60 p-3 text-sm">
                  <a href={`#/stock/${s.symbol}`} className="font-bold hover:text-accent">{s.symbol}</a>
                  <span className="text-xs text-muted">{s.mentions}×</span><span className="flex-1">{s.views}</span></div>))}</div>
              <p className="mt-2 text-xs text-muted">Click a symbol to open our own analysis — compare before acting on any YouTube tip.</p>
            </Card>
          )}
          <Warnings w={d.warnings} />
        </>
      )}

      {d && tab === "rnd" && (
        <>
          <Card title={<span className="flex items-center gap-2"><FlaskConical className="h-4 w-4" />What we learned</span>}><p className="text-[15px] leading-relaxed">{d.rnd.overview}</p></Card>
          <div className="stagger grid gap-4 lg:grid-cols-2">
            {d.rnd.learnings.map((l: any, i: number) => (
              <div key={i} className="glass glow-card rounded-2xl p-4">
                <div className="font-semibold">{l.topic}</div>
                <p className="mt-1.5 text-sm">{l.insight}</p>
                <p className="mt-2 rounded-lg bg-panel2 p-2.5 text-sm"><b className="text-accent">How to apply: </b>{l.how_to_apply}</p>
                <Sources ids={l.sources} />
              </div>
            ))}
          </div>
          <Card title="🧪 Ideas to test in our model">
            <div className="space-y-3">{d.rnd.ideas_to_test.map((x: any, i: number) => (
              <div key={i} className="rounded-xl border border-accent2/30 bg-accent2/5 p-3.5">
                <div className="font-semibold">{x.idea}</div>
                <p className="mt-1 text-sm text-muted"><b>How to test:</b> {x.how_to_test}</p>
                <Sources ids={x.sources} />
              </div>))}</div>
            <p className="mt-3 text-xs text-muted">These are ideas only. Each one has to pass a backtest on our 2-year PSX data before the model uses it.</p>
          </Card>
        </>
      )}

      {tab === "videos" && (
        <div className="stagger grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {videos.map((v: any) => (
            <div key={v.id} className="glass glow-card flex flex-col overflow-hidden rounded-2xl">
              <a href={yt(v.id)} target="_blank" className="relative block aspect-video bg-panel2">
                <img src={`https://i.ytimg.com/vi/${v.id}/mqdefault.jpg`} alt="" loading="lazy" className="h-full w-full object-cover" />
                <span className="absolute left-2 top-2 flex gap-1"><Pill kind={v.kind === "news" ? "ok" : "warn"}>{v.kind === "news" ? "news" : "R&D"}</Pill>{v.trusted && <Pill kind="ok">⭐ trusted analyst</Pill>}</span>
                {v.credibility != null && <span className="absolute right-2 top-2"><Pill kind={v.credibility >= 65 ? "ok" : v.credibility >= 40 ? "warn" : "bad"}>credibility {v.credibility}</Pill></span>}
              </a>
              <div className="flex flex-1 flex-col gap-1.5 p-4">
                <a href={yt(v.id)} target="_blank" className="font-semibold leading-snug hover:text-accent">{v.title}</a>
                <div className="text-xs text-muted">{v.channel} · {v.published}{v.lang === "ai-listen" ? " · 🎧 no captions — AI listened" : v.lang === "ai-listen-light" ? " · 🎧 no captions — AI listened to first 5 min (light)" : v.lang ? ` · captions: ${v.lang}` : ""}</div>
                {v.status !== "read" && <div className="text-xs text-muted">{v.status === "new" ? (v.error ? "🔁 will retry (YouTube was busy)" : "⏳ waiting to be read") : v.status === "no-transcript" ? (String(v.error || "").startsWith("skip-listen") ? `🔇 no captions — not worth listening (${String(v.error).slice(13)})` : "🚫 no captions and Gemini could not listen") : v.status === "skipped" ? "⏭ skipped — not about PSX / markets" : "⚠ AI could not read it (tried twice)"}</div>}
                {v.summary && <p className="text-sm">{v.summary}</p>}
                {v.hype_warning && <p className="flex gap-1.5 text-xs text-warn"><AlertTriangle className="h-3.5 w-3.5 shrink-0" />{v.hype_warning}</p>}
                {(v.news.length > 0 || v.technical.length > 0 || v.stocks.length > 0) && (
                  <details className="mt-auto text-sm"><summary className="text-xs font-medium text-accent">{v.news.length} news · {v.technical.length} technical · {v.stocks.length} stocks ▾</summary>
                    <ul className="mt-2 space-y-1 text-xs">
                      {v.news.map((n: any, i: number) => <li key={"n" + i}>📰 {n.headline}</li>)}
                      {v.technical.map((t: any, i: number) => <li key={"t" + i}>🔬 <b>{t.topic}:</b> {t.insight}</li>)}
                      {v.stocks.map((s: any, i: number) => <li key={"s" + i}>📈 <b>{s.symbol}</b> {s.view} — {s.reason}{s.target_or_level ? ` (${s.target_or_level})` : ""}</li>)}
                    </ul></details>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      <LiveFeed events={events || []} />
    </>
  );
}

function GuideView({ g, Sources }: { g: any; Sources: any }) {
  return (
    <>
      <Card title={<span className="flex items-center gap-2"><MonitorCog className="h-4 w-4" />How AKD Trade Cast works — learned from {g.based_on} YouTube videos</span>}
        right={<span className="text-xs text-muted">{g.created_at?.replace("T", " ").slice(0, 16)}</span>}>
        <p className="text-[15px] leading-relaxed">{g.overview}</p>
      </Card>
      <div className="stagger grid gap-4 lg:grid-cols-2">
        {g.how_to.map((h: any, i: number) => (
          <div key={i} className="glass glow-card rounded-2xl p-4">
            <div className="font-semibold capitalize">{h.task}</div>
            <ol className="mt-2 list-decimal space-y-1 pl-5 text-sm">{h.steps.map((x: string, j: number) => <li key={j}>{x}</li>)}</ol>
            <Sources ids={h.sources} />
          </div>
        ))}
      </div>
      <div className="grid gap-5 lg:grid-cols-2">
        <Card title={<span className="flex items-center gap-2"><Keyboard className="h-4 w-4" />Shortcut keys</span>}>
          <div className="space-y-1.5">{g.shortcuts.map((k: any, i: number) => (
            <div key={i} className="flex items-center gap-3 text-sm"><kbd className="min-w-14 rounded-md border border-line bg-panel2 px-2 py-1 text-center font-mono text-xs">{k.keys}</kbd>
              <span className="flex-1">{k.action}</span><Pill kind={k.confidence === "high" ? "ok" : k.confidence === "medium" ? "warn" : "muted"}>{k.confidence}</Pill></div>))}</div>
        </Card>
        <Card title="Order types">
          <div className="space-y-2">{g.order_types.map((o: any, i: number) => (
            <div key={i} className="rounded-xl border border-line bg-panel2/60 p-3 text-sm"><b>{o.name}</b> — {o.meaning}</div>))}</div>
        </Card>
      </div>
      <div className="grid gap-5 lg:grid-cols-2">
        <Card title="Rules & limits"><ul className="space-y-1.5 text-sm">{g.rules_and_limits.map((r: string, i: number) => <li key={i}>• {r}</li>)}</ul></Card>
        <Card title="Common errors & fixes"><div className="space-y-2">{g.errors_and_fixes.map((e: any, i: number) => (
          <div key={i} className="text-sm"><div className="text-down">⚠ {e.problem}</div><div className="text-muted">→ {e.fix}</div></div>))}</div></Card>
      </div>
      <Card title="🤖 What our trading bot should do (recommendations)">
        <ul className="space-y-1.5 text-sm">{g.bot_recommendations.map((r: string, i: number) => <li key={i}>• {r}</li>)}</ul>
        {g.unknowns?.length > 0 && <><div className="mt-4 text-xs font-semibold uppercase tracking-wider text-muted">Still unclear</div>
          <ul className="mt-1 space-y-1 text-sm text-muted">{g.unknowns.map((r: string, i: number) => <li key={i}>? {r}</li>)}</ul></>}
      </Card>
    </>
  );
}

function Warnings({ w }: { w?: string[] }) {
  if (!w?.length) return null;
  return (
    <div className="rounded-2xl border border-warn/30 bg-warn/10 p-4">
      <div className="mb-2 flex items-center gap-2 font-semibold text-warn"><AlertTriangle className="h-4 w-4" />Be careful</div>
      <ul className="space-y-1 text-sm">{w.map((x, i) => <li key={i}>• {x}</li>)}</ul>
    </div>
  );
}
