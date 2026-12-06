import { ShieldCheck, Youtube } from "lucide-react";
import { Card, Pill } from "./ui";

/** Supervisor bot: the smart model re-checks every research note against the full transcript. */
export function QualityBoard({ q }: { q: any }) {
  if (!q) return null;
  const tone = (s: number) => (s >= 80 ? "ok" : s >= 60 ? "warn" : "bad") as "ok" | "warn" | "bad";
  return (
    <>
      <Card title={<span className="flex items-center gap-2"><ShieldCheck className="h-4 w-4" />Quality check — Supervisor bot</span>}
        right={<span className="text-xs text-muted">smart model · whole transcript · every note</span>}>
        {!q.ready && (
          <p className="mb-3 rounded-xl bg-warn/10 p-3 text-sm text-warn">Waiting for Gemini key 5 — the supervisor only checks with the smart model reading the
            WHOLE transcript (a half check gives false alarms). Add the key in Settings → Free AI providers → Google Gemini (key 5).</p>
        )}
        <p className="text-sm text-muted">After a bot writes notes from a video, the supervisor reads the same video again with the smart model and checks every
          stock view and number. Wrong ones are fixed, ones never said in the video are switched off (not counted anywhere), and important views the bot
          missed are added — only with a quote that really is in the transcript.</p>
        <div className="mt-4 rounded-xl border border-accent/30 bg-accent/5 p-3 text-sm">
          <b>Key 3 + key 2 work validated by key 5: {q.bots_keys_validated} of {q.bots_keys_notes}</b>
          <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-line"><div className="h-full rounded-full bg-up transition-all" style={{ width: `${q.bots_keys_notes ? (q.bots_keys_validated / q.bots_keys_notes) * 100 : 0}%` }} /></div>
          <p className="mt-1.5 text-xs text-muted">Until a note is validated, its stock views are NOT used in the digest or the YouTube buzz.</p>
        </div>
        <div className="num mt-4 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
          {[["Notes checked", q.checked], ["Average accuracy", q.checked ? `${q.avg_score}/100` : "—"], ["Fixed", q.fixes],
            ["Switched off", q.removed], ["Missed → added", q.added], ["Waiting", q.waiting]].map(([k, v]) => (
            <div key={k as string} className="rounded-xl border border-line bg-panel2 px-3 py-2"><div className="text-[11px] text-muted">{k}</div><div className="text-lg font-bold">{v}</div></div>
          ))}
        </div>
      </Card>
      <div className="space-y-3">
        {(q.items || []).map((r: any) => (
          <div key={r.video} className="glass rounded-2xl p-4">
            <div className="flex flex-wrap items-center gap-2">
              <Pill kind={tone(r.score)}>{r.score}/100</Pill>
              <a href={`https://www.youtube.com/watch?v=${r.video}`} target="_blank" className="flex items-center gap-1.5 font-semibold hover:text-accent">
                <Youtube className="h-4 w-4 text-down" />{r.title}</a>
              <div className="flex-1" /><span className="text-xs text-muted">{r.channel} · {r.at?.replace("T", " ").slice(0, 16)}</span>
            </div>
            {r.summary && <p className="mt-2 text-sm">{r.summary}</p>}
            <div className="mt-2 flex flex-wrap gap-1.5 text-xs">
              {(r.fixes || []).map((f: string) => <Pill key={f} kind="warn">fixed: {f}</Pill>)}
              {(r.removed || []).map((f: string) => <Pill key={f} kind="bad">not in video: {f}</Pill>)}
              {(r.added || []).map((f: string) => <Pill key={f} kind="ok">missed, added: {f}</Pill>)}
              {(r.number_issues || []).map((n: any, i: number) => <Pill key={i} kind="bad">number {n.status === "wrong" ? "wrong" : "not said"}: {String(n.claim).slice(0, 60)}</Pill>)}
              {!r.fixes?.length && !r.removed?.length && !r.added?.length && !r.number_issues?.length && <Pill kind="ok">all correct</Pill>}
            </div>
          </div>
        ))}
      </div>
    </>
  );
}
