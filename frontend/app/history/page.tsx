"use client";

import { Fragment, useEffect, useState } from "react";
import { Button, Empty, Panel, ReasonTag, Segmented, Select, SideTag, Stat } from "@/components/ui";
import { api } from "@/lib/api";
import { useLive } from "@/lib/live";
import { cx, digitsFor, duration, money, num, pct, price, time, tone } from "@/lib/format";
import type { Trade, TradeStats } from "@/lib/types";

type Signal = { id: string; symbol: string; direction: string; confidence: number; strategies: string[]; status: string;
  status_reason: string; created_at: string };
type OrderEvent = { id: number; action: string; attempt: number; retcode: number; success: boolean; message: string; latency_ms: number; created_at: string };

const PAGE = 50;

export default function History() {
  const { snap, tradeEvents } = useLive();
  const [tab, setTab] = useState<"trades" | "signals">("trades");
  const [status, setStatus] = useState("CLOSED");
  const [symbol, setSymbol] = useState("");
  const [page, setPage] = useState(0);
  const [data, setData] = useState<{ items: Trade[]; total: number }>({ items: [], total: 0 });
  const [signals, setSignals] = useState<Signal[]>([]);
  const [stats, setStats] = useState<TradeStats | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [events, setEvents] = useState<OrderEvent[]>([]);

  useEffect(() => {
    const q = new URLSearchParams({ limit: String(PAGE), offset: String(page * PAGE) });
    if (status) q.set("status", status);
    if (symbol) q.set("symbol", symbol);
    api.get<{ items: Trade[]; total: number }>(`/api/trades?${q}`).then(setData).catch(() => undefined);
  }, [status, symbol, page, tradeEvents]);
  useEffect(() => { api.get<{ all_time: TradeStats }>("/api/stats").then((s) => setStats(s.all_time)).catch(() => undefined); }, [tradeEvents]);
  useEffect(() => { if (tab === "signals") api.get<Signal[]>("/api/signals?limit=300").then(setSignals).catch(() => undefined); }, [tab, tradeEvents]);

  const toggle = (cid: string) => {
    if (expanded === cid) return setExpanded(null);
    setExpanded(cid);
    api.get<OrderEvent[]>(`/api/trades/${cid}/events`).then(setEvents).catch(() => setEvents([]));
  };
  const ccy = snap?.account?.currency || "USD";
  const pages = Math.max(1, Math.ceil(data.total / PAGE));

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[19px] font-semibold tracking-tight text-fog-100">Trade history</h1>
          <p className="text-[13px] text-fog-500">Every trade with entry/exit, costs, closing reason, strategy and execution time. Click a row for its order audit trail.</p>
        </div>
        <Segmented value={tab} onChange={setTab} options={[{ value: "trades", label: "Trades" }, { value: "signals", label: "Signals" }]} />
      </div>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-6">
        <Stat label="Closed trades" value={stats?.total_trades ?? 0} />
        <Stat label="Win rate" value={pct(stats?.win_rate)} />
        <Stat label="Net profit" value={money(stats?.net_profit, ccy, true)} valueClass={tone(stats?.net_profit)} />
        <Stat label="Profit factor" value={stats?.profit_factor == null ? "—" : num(stats.profit_factor, 2)} />
        <Stat label="Avg win" value={money(stats?.avg_win, ccy)} valueClass="text-long-400" sub={<>avg loss <span className="text-short-300">{money(stats?.avg_loss, ccy)}</span></>} />
        <Stat label="Commissions" value={money(stats?.commissions, ccy)} />
      </div>

      {tab === "trades" ? (
        <Panel title={`${data.total} trades`} right={<>
          <div className="w-32"><Select value={status} onChange={(v) => { setStatus(v); setPage(0); }}
            options={[{ value: "", label: "All statuses" }, { value: "CLOSED", label: "Closed" }, { value: "OPEN", label: "Open" }, { value: "FAILED", label: "Failed" }]} /></div>
          <div className="w-32"><Select value={symbol} onChange={(v) => { setSymbol(v); setPage(0); }}
            options={[{ value: "", label: "All symbols" }, ...(snap?.engine.symbols ?? []).map((s) => ({ value: s, label: s }))]} /></div>
        </>} bodyClass="p-0">
          {!data.items.length ? <div className="p-4"><Empty title="No trades match these filters" /></div> : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[1100px] text-[13px]">
                <thead><tr className="label border-b border-ink-700/70 text-left [&>th]:px-4 [&>th]:py-2.5 [&>th]:font-medium">
                  <th>Opened</th><th>Symbol</th><th>Side</th><th className="text-right">Lots</th><th className="text-right">Entry</th>
                  <th className="text-right">Exit</th><th className="text-right">Gross</th><th className="text-right">Costs</th>
                  <th className="text-right">Net</th><th>Reason</th><th>Strategy</th><th className="text-right">Conf</th><th>Held</th><th className="text-right">Exec</th></tr></thead>
                <tbody>{data.items.map((t) => {
                  const d = digitsFor(t.symbol);
                  return (
                    <Fragment key={t.id}>
                      <tr onClick={() => toggle(t.client_order_id)} className="cursor-pointer border-b border-ink-700/40 hover:bg-ink-800/60 [&>td]:px-4 [&>td]:py-2">
                        <td className="num whitespace-nowrap text-fog-500">{time(t.open_time, true)}</td>
                        <td className="text-fog-100">{t.symbol}</td><td><SideTag side={t.side} /></td>
                        <td className="num text-right">{t.volume.toFixed(2)}</td>
                        <td className="num text-right text-fog-300">{price(t.entry_price, d)}</td>
                        <td className="num text-right">{price(t.exit_price, d)}</td>
                        <td className={cx("num text-right", tone(t.profit))}>{t.status === "CLOSED" ? money(t.profit, ccy, true) : "—"}</td>
                        <td className="num text-right text-fog-500">{t.status === "CLOSED" ? money(t.commission + t.swap, ccy) : "—"}</td>
                        <td className={cx("num text-right font-medium", tone(t.net_profit))}>{t.status === "CLOSED" ? money(t.net_profit, ccy, true) : t.status}</td>
                        <td>{t.status === "FAILED" ? <span className="text-xs text-short-300">{String(t.meta?.error ?? "failed")}</span> : <ReasonTag reason={t.close_reason} />}</td>
                        <td className="max-w-[160px] truncate text-xs text-fog-400" title={t.strategy}>{t.strategy}</td>
                        <td className="num text-right text-fog-400">{t.confidence ? t.confidence.toFixed(0) : "—"}</td>
                        <td className="num text-fog-400">{duration(t.duration_s)}</td>
                        <td className="num text-right text-fog-500">{t.execution_ms ? `${t.execution_ms.toFixed(0)}ms` : "—"}</td>
                      </tr>
                      {expanded === t.client_order_id && (
                        <tr className="bg-ink-900/70"><td colSpan={14} className="px-4 py-3">
                          <div className="label mb-2">Order audit · {t.client_order_id}</div>
                          {events.length ? (
                            <ul className="space-y-1 text-xs">{events.map((e) => (
                              <li key={e.id} className="num flex gap-4 text-fog-400">
                                <span className="text-fog-600">{time(e.created_at)}</span><span className="w-12 text-fog-300">{e.action}</span>
                                <span>try {e.attempt}</span><span className={e.success ? "text-long-400" : "text-short-300"}>{e.retcode}</span>
                                <span className="flex-1 font-sans">{e.message}</span><span>{e.latency_ms.toFixed(1)}ms</span></li>))}</ul>
                          ) : <span className="text-xs text-fog-500">No broker requests recorded for this trade.</span>}
                          {Array.isArray(t.meta?.reasons) && <div className="mt-2 text-xs text-fog-400">Signal: {(t.meta.reasons as string[]).join(" · ")}</div>}
                        </td></tr>
                      )}
                    </Fragment>
                  );
                })}</tbody>
              </table>
            </div>
          )}
          <div className="flex items-center justify-end gap-2 border-t border-ink-700/60 px-4 py-2.5 text-xs text-fog-500">
            <span className="num">page {page + 1} / {pages}</span>
            <Button size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>Prev</Button>
            <Button size="sm" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>Next</Button>
          </div>
        </Panel>
      ) : (
        <Panel title="Signal journal" bodyClass="p-0">
          {!signals.length ? <div className="p-4"><Empty title="No signals recorded yet" /></div> : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[800px] text-[13px]">
                <thead><tr className="label border-b border-ink-700/70 text-left [&>th]:px-4 [&>th]:py-2.5 [&>th]:font-medium">
                  <th>Time</th><th>Symbol</th><th>Side</th><th className="text-right">Conf</th><th>Strategies</th><th>Outcome</th><th>Detail</th></tr></thead>
                <tbody>{signals.map((s) => (
                  <tr key={s.id} className="border-b border-ink-700/40 last:border-0 [&>td]:px-4 [&>td]:py-2">
                    <td className="num whitespace-nowrap text-fog-500">{time(s.created_at, true)}</td><td className="text-fog-100">{s.symbol}</td>
                    <td><SideTag side={s.direction} /></td><td className="num text-right">{s.confidence.toFixed(0)}</td>
                    <td className="text-xs text-fog-400">{s.strategies.join(" + ")}</td>
                    <td><span className={cx("text-2xs font-semibold uppercase tracking-wider",
                      s.status === "EXECUTED" ? "text-long-400" : s.status === "PENDING_APPROVAL" ? "text-brass-300" : "text-fog-500")}>{s.status.replace("_", " ")}</span></td>
                    <td className="max-w-[360px] truncate text-xs text-fog-500" title={s.status_reason}>{s.status_reason}</td>
                  </tr>))}</tbody>
              </table>
            </div>
          )}
        </Panel>
      )}
    </div>
  );
}
