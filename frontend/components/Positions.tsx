"use client";

import { useLive } from "@/lib/live";
import { cx, digitsFor, duration, money, price, tone } from "@/lib/format";
import type { PositionView } from "@/lib/types";
import { Button, Empty, SideTag } from "./ui";

function QuickBar({ p }: { p: PositionView }) {
  if (!p.quick_target) return null;
  const ratio = Math.max(-1, Math.min(1, p.net_profit / p.quick_target));
  return (
    <div className="relative mt-1 h-[3px] w-24 rounded-full bg-ink-700" title={`Net ${p.net_profit.toFixed(2)} / quick target ${p.quick_target}`}>
      <span className="absolute left-1/2 top-[-2px] h-[7px] w-px bg-fog-600" />
      <span className={cx("absolute top-0 h-full rounded-full", ratio >= 0 ? "left-1/2 bg-long-400" : "right-1/2 bg-short-400")}
        style={{ width: `${Math.abs(ratio) * 50}%` }} />
    </div>
  );
}

export function PositionsTable({ positions, compact = false }: { positions: PositionView[]; compact?: boolean }) {
  const { command, snap } = useLive();
  const ccy = snap?.account?.currency || "USD";
  if (!positions.length) return (
    <Empty title="No open positions">
      {snap?.status === "RUNNING" ? "The engine is scanning the market for the next valid opportunity." : "Start the bot to begin trading."}
    </Empty>
  );
  return (
    <div className="-mx-4 overflow-x-auto">
      <table className="w-full min-w-[760px] text-[13px]">
        <thead>
          <tr className="label border-b border-ink-700/70 text-left [&>th]:px-4 [&>th]:pb-2 [&>th]:font-medium">
            <th>Symbol</th><th>Side</th><th className="text-right">Lots</th><th className="text-right">Entry</th>
            <th className="text-right">Current</th>{!compact && <><th className="text-right">SL</th><th className="text-right">TP</th></>}
            <th className="text-right">Net P/L</th><th>Duration</th>{!compact && <th>Strategy</th>}<th>Status</th><th />
          </tr>
        </thead>
        <tbody>
          {positions.map((p) => {
            const d = digitsFor(p.symbol);
            return (
              <tr key={p.ticket} className="border-b border-ink-700/40 last:border-0 hover:bg-ink-800/60 [&>td]:px-4 [&>td]:py-2.5">
                <td><div className="font-medium text-fog-100">{p.symbol}</div><div className="num text-2xs text-fog-600">#{p.ticket}</div></td>
                <td><SideTag side={p.side} /></td>
                <td className="num text-right">{p.volume.toFixed(2)}</td>
                <td className="num text-right text-fog-300">{price(p.entry_price, d)}</td>
                <td className="num text-right">{price(p.current_price, d)}</td>
                {!compact && <>
                  <td className="num text-right text-short-300/80">{price(p.sl, d)}</td>
                  <td className="num text-right text-long-300/80">{price(p.tp, d)}</td>
                </>}
                <td className="text-right">
                  <div className={cx("num font-medium", tone(p.net_profit))}>{money(p.net_profit, ccy, true)}</div>
                  <div className="flex justify-end"><QuickBar p={p} /></div>
                </td>
                <td className="num text-fog-400">{duration(p.duration_s)}</td>
                {!compact && <td className="max-w-[180px] truncate text-xs text-fog-400" title={p.strategy}>{p.strategy}</td>}
                <td><span className={cx("text-2xs font-medium uppercase tracking-wider",
                  p.status === "CLOSING" ? "text-brass-300" : p.status === "PROTECTED" ? "text-signal-400" : "text-fog-400")}>{p.status}</span></td>
                <td className="text-right">
                  <Button size="sm" tone="ghost" onClick={() => command(`/api/positions/${p.ticket}/close`, undefined, `Closing #${p.ticket}`)}>Close</Button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
