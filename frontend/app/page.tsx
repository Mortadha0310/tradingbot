"use client";

import { useEffect, useMemo, useState } from "react";
import { EquityChart } from "@/components/charts";
import { PositionsTable } from "@/components/Positions";
import { Badge, Meter, Panel, Segmented, Stat } from "@/components/ui";
import { api } from "@/lib/api";
import { useLive } from "@/lib/live";
import { cx, money, num, pct, time, tone } from "@/lib/format";
import type { BotSettings, TradeStats } from "@/lib/types";

type EqPoint = { ts: string; equity: number; balance: number };

export default function Overview() {
  const { snap, logs, tradeEvents } = useLive();
  const [hours, setHours] = useState("24");
  const [curve, setCurve] = useState<EqPoint[]>([]);
  const [allTime, setAllTime] = useState<TradeStats | null>(null);
  const [settings, setSettings] = useState<BotSettings | null>(null);

  useEffect(() => {
    const load = () => api.get<EqPoint[]>(`/api/equity?hours=${hours}`).then(setCurve).catch(() => undefined);
    load();
    const t = setInterval(load, 30_000);
    return () => clearInterval(t);
  }, [hours]);
  useEffect(() => {
    api.get<{ all_time: TradeStats }>("/api/stats").then((s) => setAllTime(s.all_time)).catch(() => undefined);
  }, [tradeEvents]);
  useEffect(() => { api.get<{ settings: BotSettings }>("/api/settings").then((s) => setSettings(s.settings)).catch(() => undefined); }, []);

  const points = useMemo(() => {
    const p = curve.map((c) => ({ time: Math.floor(new Date(c.ts).getTime() / 1000), value: c.equity }));
    if (snap?.account) p.push({ time: Math.floor(snap.ts), value: snap.account.equity });
    return p;
  }, [curve, snap?.account, snap?.ts]);

  const acc = snap?.account;
  const ccy = acc?.currency || "USD";
  const r = snap?.risk;
  const t = snap?.today;
  const lossUsed = r ? Math.max(0, -r.daily_pnl) : 0;
  const floating = snap?.positions.reduce((s, p) => s + p.net_profit, 0) ?? 0;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[19px] font-semibold tracking-tight text-fog-100">Overview</h1>
          <p className="text-[13px] text-fog-500">
            {acc ? <>Account <span className="num text-fog-300">{acc.login}</span> · {acc.server} · 1:{acc.leverage}</> : "Waiting for broker connection…"}
          </p>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {snap?.engine.symbols.map((s) => <Badge key={s}>{s}</Badge>)}
          {snap && <Badge tone="brass">{snap.engine.timeframe}</Badge>}
        </div>
      </div>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 min-[1760px]:grid-cols-8">
        <Stat label="Balance" value={money(acc?.balance, ccy)} />
        <Stat label="Equity" value={money(acc?.equity, ccy)} sub={<span className={tone(floating)}>floating {money(floating, ccy, true)}</span>} />
        <Stat label="Daily P/L" accent={(r?.daily_pnl ?? 0) >= 0 ? "long" : "short"} value={money(r?.daily_pnl, ccy, true)}
          valueClass={tone(r?.daily_pnl)} sub={`realized ${money(r?.realized_today, ccy, true)}`} />
        <Stat label="Daily profit" value={money(t?.gross_profit, ccy)} valueClass="text-long-400" sub={`${t?.winning_trades ?? 0} winning trades`} />
        <Stat label="Daily loss" value={money(t ? -t.gross_loss : null, ccy)} valueClass="text-short-400" sub={`${t?.losing_trades ?? 0} losing trades`} />
        <Stat label="Trades today" value={t?.total_trades ?? 0} sub={`${allTime?.total_trades ?? 0} all-time`} />
        <Stat label="Win rate" value={pct(t?.win_rate)} sub={`all-time ${pct(allTime?.win_rate)}`} />
        <Stat label="Drawdown" value={pct(r?.drawdown_pct, 2)} valueClass={(r?.drawdown_pct ?? 0) > 3 ? "text-short-400" : undefined}
          sub={`peak ${money(r?.peak_equity, ccy)}`} />
      </div>

      <div className="grid gap-4 xl:grid-cols-[1fr_340px]">
        <Panel title="Equity curve" right={
          <Segmented size="sm" value={hours} onChange={setHours}
            options={[{ value: "6", label: "6H" }, { value: "24", label: "24H" }, { value: "168", label: "7D" }, { value: "720", label: "30D" }]} />}>
          {points.length > 1 ? <EquityChart points={points} height={250} />
            : <div className="grid-bg flex h-[250px] items-center justify-center rounded-[8px] text-xs text-fog-500">Equity history builds up while the bot runs (snapshot every 30 s).</div>}
        </Panel>

        <Panel title="Risk limits" right={r?.suspended ? <Badge tone="short">suspended</Badge> : <Badge tone="long">within limits</Badge>}>
          <div className="space-y-4">
            <RiskRow label="Daily loss used" value={`${money(lossUsed, ccy)} / ${money(r?.daily_loss_limit, ccy)}`}
              ratio={r?.daily_loss_limit ? lossUsed / r.daily_loss_limit : 0} />
            <RiskRow label="Account drawdown" value={`${num(r?.drawdown_pct, 2)}% / ${num(settings?.risk.max_drawdown_pct, 1)}%`}
              ratio={settings ? (r?.drawdown_pct ?? 0) / settings.risk.max_drawdown_pct : 0} />
            <RiskRow label="Consecutive losses" value={`${r?.consecutive_losses ?? 0} / ${settings?.risk.max_consecutive_losses ?? "—"}`}
              ratio={settings ? (r?.consecutive_losses ?? 0) / settings.risk.max_consecutive_losses : 0} />
            <RiskRow label="Trades today" value={`${r?.trades_today ?? 0} / ${settings?.trading.max_trades_per_day ?? "—"}`}
              ratio={settings ? (r?.trades_today ?? 0) / settings.trading.max_trades_per_day : 0} />
            <RiskRow label="Open positions" value={`${snap?.positions.length ?? 0} / ${settings?.trading.max_positions ?? "—"}`}
              ratio={settings ? (snap?.positions.length ?? 0) / settings.trading.max_positions : 0} />
            <div className="grid grid-cols-2 gap-3 border-t border-ink-700/60 pt-3 text-xs">
              <div><div className="label">Margin level</div><div className="num mt-1 text-fog-100">{acc?.margin ? pct(acc.margin_level, 0) : "—"}</div></div>
              <div><div className="label">Free margin</div><div className="num mt-1 text-fog-100">{money(acc?.free_margin, ccy)}</div></div>
            </div>
            {r?.suspended && <p className="rounded-[7px] border border-short-500/30 bg-short-900/50 p-2.5 text-xs text-short-300">{r.suspend_reason}</p>}
          </div>
        </Panel>
      </div>

      <div className="grid gap-4 xl:grid-cols-[1fr_400px]">
        <Panel title={`Open positions · ${snap?.positions.length ?? 0}`}>
          <PositionsTable positions={snap?.positions ?? []} compact />
        </Panel>
        <Panel title="Activity" bodyClass="p-0">
          <ul className="max-h-[320px] divide-y divide-ink-700/50 overflow-y-auto">
            {logs.slice(0, 40).map((l) => (
              <li key={l.id} className="flex gap-3 px-4 py-2 text-xs">
                <span className="num shrink-0 text-fog-600">{time(l.ts)}</span>
                <span className={cx("leading-relaxed", l.level === "ERROR" ? "text-short-300" : l.level === "WARNING" ? "text-brass-300"
                  : l.category === "trade" ? "text-fog-100" : "text-fog-400")}>{l.message}</span>
              </li>
            ))}
            {!logs.length && <li className="px-4 py-6 text-center text-xs text-fog-500">No activity yet.</li>}
          </ul>
        </Panel>
      </div>

      {!!snap?.warnings.length && (
        <Panel title="Configuration warnings">
          <ul className="list-disc space-y-1 pl-4 text-[13px] text-brass-300">{snap.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
        </Panel>
      )}
    </div>
  );
}

function RiskRow({ label, value, ratio }: { label: string; value: string; ratio: number }) {
  const t = ratio >= 0.85 ? "short" : ratio >= 0.6 ? "brass" : "long";
  return (
    <div>
      <div className="mb-1.5 flex items-center justify-between text-xs">
        <span className="text-fog-400">{label}</span><span className="num text-fog-100">{value}</span>
      </div>
      <Meter value={ratio * 100} tone={t} />
    </div>
  );
}
