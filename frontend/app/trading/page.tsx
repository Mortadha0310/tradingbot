"use client";

import { useEffect, useState } from "react";
import { PositionsTable } from "@/components/Positions";
import { Badge, Button, Empty, Meter, Panel, ReasonTag, SideTag } from "@/components/ui";
import { api } from "@/lib/api";
import { useLive } from "@/lib/live";
import { cx, digitsFor, duration, money, price, time, tone } from "@/lib/format";
import type { Pending, Trade } from "@/lib/types";

function ApprovalCard({ item }: { item: Pending }) {
  const { command } = useLive();
  const s = item.signal;
  const d = digitsFor(s.symbol);
  const [left, setLeft] = useState(Math.max(0, item.expires - Date.now() / 1000));
  useEffect(() => {
    const t = setInterval(() => setLeft(Math.max(0, item.expires - Date.now() / 1000)), 1000);
    return () => clearInterval(t);
  }, [item.expires]);
  return (
    <div className={cx("animate-rise rounded-[10px] border bg-ink-850 p-4",
      s.direction === "BUY" ? "border-long-500/40" : "border-short-500/40")}>
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <SideTag side={s.direction} />
          <span className="text-[15px] font-semibold text-fog-100">{s.symbol}</span>
          <Badge>{s.timeframe}</Badge><Badge tone="info">{s.regime}</Badge>
        </div>
        <span className="num text-xs text-fog-500">expires {duration(left)}</span>
      </div>
      <div className="mt-3 grid grid-cols-2 gap-3 text-xs sm:grid-cols-5">
        <div><div className="label">Confidence</div><div className="num mt-1 text-[15px] text-brass-300">{s.confidence.toFixed(0)}</div></div>
        <div><div className="label">Lots</div><div className="num mt-1 text-fog-100">{item.plan.volume}</div></div>
        <div><div className="label">Stop loss</div><div className="num mt-1 text-short-300">{price(item.plan.sl, d)}</div></div>
        <div><div className="label">Take profit</div><div className="num mt-1 text-long-300">{price(item.plan.tp, d)}</div></div>
        <div><div className="label">Risk · R:R</div><div className="num mt-1 text-fog-100">{money(item.plan.risk_amount)} · {item.plan.reward_risk}</div></div>
      </div>
      <ul className="mt-3 space-y-0.5 text-xs text-fog-400">
        {s.reasons.map((r) => <li key={r}>· {r}</li>)}
      </ul>
      <div className="mt-4 flex gap-2">
        <Button tone={s.direction === "BUY" ? "long" : "short"} onClick={() => command(`/api/signals/${s.id}/approve`, undefined, "Order sent")}>
          Approve {s.direction}
        </Button>
        <Button tone="ghost" onClick={() => command(`/api/signals/${s.id}/reject`, undefined, "Signal declined")}>Decline</Button>
      </div>
      <p className="mt-3 text-2xs text-fog-600">Confidence is a heuristic quality score, not a probability of profit.</p>
    </div>
  );
}

export default function Trading() {
  const { snap, tradeEvents } = useLive();
  const [recent, setRecent] = useState<Trade[]>([]);
  useEffect(() => {
    api.get<{ items: Trade[] }>("/api/trades?status=CLOSED&limit=12").then((r) => setRecent(r.items)).catch(() => undefined);
  }, [tradeEvents]);
  const ccy = snap?.account?.currency || "USD";
  const symbols = Object.values(snap?.analysis ?? {});

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-[19px] font-semibold tracking-tight text-fog-100">Live trading</h1>
        <p className="text-[13px] text-fog-500">Real-time position monitoring. Exits are managed automatically in SEMI and FULL AUTO modes.</p>
      </div>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
        {symbols.map((a) => {
          const sig = a.evaluation?.direction;
          return (
            <div key={a.symbol} className="rounded-[10px] border border-ink-700/80 bg-ink-850 px-4 py-3">
              <div className="flex items-center justify-between">
                <span className="text-[13px] font-semibold text-fog-100">{a.symbol}</span>
                {sig && sig !== "NONE" ? <SideTag side={sig} /> : <span className="text-2xs uppercase tracking-wider text-fog-600">no signal</span>}
              </div>
              <div className="num mt-2 flex items-baseline gap-2 text-[15px]">
                <span className="text-short-300">{price(a.bid, a.digits)}</span><span className="text-fog-600">/</span>
                <span className="text-long-300">{price(a.ask, a.digits)}</span>
              </div>
              <div className="mt-2 flex items-center justify-between text-2xs text-fog-500">
                <span>spread <span className="num text-fog-300">{a.spread_points?.toFixed(0) ?? "—"}</span></span>
                <span>conf <span className="num text-fog-300">{a.evaluation?.confidence?.toFixed(0) ?? "—"}</span></span>
              </div>
              <Meter className="mt-1.5" value={a.evaluation?.confidence ?? 0} tone={a.context?.tradable ? "brass" : "short"} />
              {snap?.diagnostics?.[a.symbol]?.last && snap.diagnostics[a.symbol].last !== "TRADED" && (
                <div className="mt-2 truncate text-2xs text-fog-500" title={snap.diagnostics[a.symbol].last}>{snap.diagnostics[a.symbol].last}</div>
              )}
            </div>
          );
        })}
      </div>

      {!!snap?.pending.length && (
        <div className="space-y-2">
          <div className="label !text-brass-300">Awaiting your approval · {snap.pending.length}</div>
          <div className="grid gap-3 lg:grid-cols-2">{snap.pending.map((p) => <ApprovalCard key={p.signal.id} item={p} />)}</div>
        </div>
      )}

      <Panel title={`Active positions · ${snap?.positions.length ?? 0}`}
        right={<span className="num text-xs text-fog-500">floating <span className={tone(snap?.positions.reduce((s, p) => s + p.net_profit, 0))}>
          {money(snap?.positions.reduce((s, p) => s + p.net_profit, 0) ?? 0, ccy, true)}</span></span>}>
        <PositionsTable positions={snap?.positions ?? []} />
      </Panel>

      <Panel title="Recently closed">
        {!recent.length ? <Empty title="No closed trades yet" /> : (
          <div className="-mx-4 overflow-x-auto">
            <table className="w-full min-w-[720px] text-[13px]">
              <thead><tr className="label border-b border-ink-700/70 text-left [&>th]:px-4 [&>th]:pb-2 [&>th]:font-medium">
                <th>Closed</th><th>Symbol</th><th>Side</th><th className="text-right">Entry</th><th className="text-right">Exit</th>
                <th className="text-right">Net</th><th>Reason</th><th>Held</th></tr></thead>
              <tbody>{recent.map((t) => (
                <tr key={t.id} className="border-b border-ink-700/40 last:border-0 [&>td]:px-4 [&>td]:py-2">
                  <td className="num text-fog-500">{time(t.close_time)}</td><td className="text-fog-100">{t.symbol}</td>
                  <td><SideTag side={t.side} /></td>
                  <td className="num text-right text-fog-300">{price(t.entry_price, digitsFor(t.symbol))}</td>
                  <td className="num text-right">{price(t.exit_price, digitsFor(t.symbol))}</td>
                  <td className={cx("num text-right font-medium", tone(t.net_profit))}>{money(t.net_profit, ccy, true)}</td>
                  <td><ReasonTag reason={t.close_reason} /></td>
                  <td className="num text-fog-400">{duration(t.duration_s)}</td>
                </tr>))}</tbody>
            </table>
          </div>
        )}
      </Panel>
    </div>
  );
}
