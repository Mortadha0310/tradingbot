"use client";

import { useMemo, useState } from "react";
import { Panel, Segmented, TextInput } from "@/components/ui";
import { useLive } from "@/lib/live";
import { cx, time } from "@/lib/format";

export default function Logs() {
  const { logs } = useLive();
  const [level, setLevel] = useState("ALL");
  const [q, setQ] = useState("");
  const rows = useMemo(() => logs.filter((l) => (level === "ALL" || l.level === level)
    && (!q || `${l.category} ${l.message}`.toLowerCase().includes(q.toLowerCase()))), [logs, level, q]);
  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-[19px] font-semibold tracking-tight text-fog-100">Activity log</h1>
        <p className="text-[13px] text-fog-500">Every engine action is persisted to the database and streamed here in real time.</p>
      </div>
      <Panel title={`${rows.length} entries`} right={<>
        <div className="w-56"><TextInput placeholder="Filter…" value={q} onChange={(e) => setQ(e.target.value)} /></div>
        <Segmented size="sm" value={level} onChange={setLevel} options={["ALL", "INFO", "WARNING", "ERROR"].map((v) => ({ value: v, label: v }))} />
      </>} bodyClass="p-0">
        <div className="max-h-[calc(100vh-240px)] overflow-y-auto font-mono text-xs">
          {rows.map((l) => (
            <div key={l.id} className="flex gap-4 border-b border-ink-700/40 px-4 py-1.5 hover:bg-ink-800/50">
              <span className="shrink-0 text-fog-600">{time(l.ts, true)}</span>
              <span className={cx("w-14 shrink-0", l.level === "ERROR" ? "text-short-400" : l.level === "WARNING" ? "text-brass-400" : "text-fog-500")}>{l.level}</span>
              <span className="w-24 shrink-0 text-signal-400">{l.category}</span>
              <span className="text-fog-300">{l.message}</span>
            </div>
          ))}
          {!rows.length && <div className="px-4 py-8 text-center text-fog-500">No entries.</div>}
        </div>
      </Panel>
    </div>
  );
}
