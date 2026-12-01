"use client";

import { useEffect, useMemo, useState } from "react";
import { EquityChart } from "@/components/charts";
import { Badge, Button, Empty, Field, NumberInput, Panel, Select, Stat, Toggle } from "@/components/ui";
import { api } from "@/lib/api";
import { useLive } from "@/lib/live";
import { cx, duration, money, num, pct, time, tone } from "@/lib/format";
import type { BacktestMetrics } from "@/lib/types";

type Run = { id: number; label: string; metrics: BacktestMetrics; created_at?: string; symbol?: string; timeframe?: string };
type Detail = Run & { equity_curve: { time: number; equity: number }[];
  trades: { side: string; entry_time: number; exit_time: number; entry_price: number; exit_price: number; net: number; reason: string; strategy: string }[] };

export default function Backtest() {
  const { snap, notify } = useLive();
  const [form, setForm] = useState({ symbol: "EURUSD", timeframe: "M1", bars: 3000, initial_balance: 10000,
    commission_per_lot_side: 3.5, slippage_points: 1, compare: true, spread: 0 });
  const [running, setRunning] = useState(false);
  const [runs, setRuns] = useState<Run[]>([]);
  const [history, setHistory] = useState<Run[]>([]);
  const [detail, setDetail] = useState<Detail | null>(null);

  useEffect(() => { if (snap?.engine.symbols[0]) setForm((f) => ({ ...f, symbol: snap.engine.symbols.includes(f.symbol) ? f.symbol : snap.engine.symbols[0] })); },
    [snap?.engine.symbols]);  // eslint-disable-line react-hooks/exhaustive-deps
  const loadHistory = () => api.get<Run[]>("/api/backtests?limit=30").then(setHistory).catch(() => undefined);
  useEffect(() => { loadHistory(); }, []);

  const open = (id: number) => api.get<Detail>(`/api/backtests/${id}`).then(setDetail).catch((e) => notify("err", e.message));

  const run = async () => {
    setRunning(true);
    try {
      const r = await api.post<{ runs: Run[] }>("/api/backtest", { symbol: form.symbol, timeframe: form.timeframe, bars: form.bars,
        initial_balance: form.initial_balance, commission_per_lot_side: form.commission_per_lot_side,
        slippage_points: form.slippage_points, spread_points: form.spread > 0 ? form.spread : null, compare: form.compare });
      setRuns(r.runs);
      open(r.runs[0].id);
      loadHistory();
      notify("ok", `Backtest finished: ${r.runs.length} run(s)`);
    } catch (e) { notify("err", (e as Error).message); } finally { setRunning(false); }
  };

  const symbols = snap?.engine.symbols ?? ["EURUSD"];
  const m = detail?.metrics;
  const curve = useMemo(() => (detail?.equity_curve ?? []).map((p) => ({ time: p.time, value: p.equity })), [detail]);
  const sorted = [...runs].sort((a, b) => (b.metrics.net_profit ?? 0) - (a.metrics.net_profit ?? 0));

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-[19px] font-semibold tracking-tight text-fog-100">Backtesting</h1>
        <p className="text-[13px] text-fog-500">Replays broker history bar-by-bar through the same analysis, strategies, risk sizing and exit rules as the live engine.
          Conservative fills: next-bar-open entries, SL assumed first when a bar touches both.</p>
      </div>

      <Panel title="Run configuration" right={<Badge tone="info">uses current settings</Badge>}>
        <div className="grid grid-cols-2 gap-4 md:grid-cols-4 xl:grid-cols-8">
          <Field label="Symbol"><Select value={form.symbol} onChange={(v) => setForm({ ...form, symbol: v })} options={symbols.map((s) => ({ value: s, label: s }))} /></Field>
          <Field label="Timeframe"><Select value={form.timeframe} onChange={(v) => setForm({ ...form, timeframe: v })} options={["M1", "M5", "M15"].map((v) => ({ value: v, label: v }))} /></Field>
          <Field label="Bars"><NumberInput value={form.bars} step={500} min={300} max={20000} onChange={(v) => setForm({ ...form, bars: Math.round(v) })} /></Field>
          <Field label="Start balance"><NumberInput value={form.initial_balance} step={1000} onChange={(v) => setForm({ ...form, initial_balance: v })} /></Field>
          <Field label="Commission" hint="per lot per side"><NumberInput value={form.commission_per_lot_side} step={0.5} onChange={(v) => setForm({ ...form, commission_per_lot_side: v })} /></Field>
          <Field label="Slippage" hint="points per fill"><NumberInput value={form.slippage_points} step={1} onChange={(v) => setForm({ ...form, slippage_points: v })} /></Field>
          <Field label="Fixed spread" hint="0 = historical"><NumberInput value={form.spread} step={1} onChange={(v) => setForm({ ...form, spread: v })} /></Field>
          <div className="flex flex-col justify-end gap-2">
            <Toggle checked={form.compare} onChange={(v) => setForm({ ...form, compare: v })} label="Compare strategies" />
          </div>
        </div>
        <div className="mt-4 flex items-center gap-3">
          <Button tone="primary" onClick={run} disabled={running}>{running ? "Running…" : "Run backtest"}</Button>
          {running && <span className="text-xs text-fog-500">Computing indicators and votes for every bar — larger samples take longer.</span>}
        </div>
      </Panel>

      {!!sorted.length && (
        <Panel title="Strategy comparison" bodyClass="p-0">
          <div className="overflow-x-auto">
            <table className="w-full min-w-[900px] text-[13px]">
              <thead><tr className="label border-b border-ink-700/70 text-left [&>th]:px-4 [&>th]:py-2.5 [&>th]:font-medium">
                <th>Configuration</th><th className="text-right">Trades</th><th className="text-right">Win rate</th><th className="text-right">Profit factor</th>
                <th className="text-right">Net profit</th><th className="text-right">Max DD</th><th className="text-right">Avg win</th>
                <th className="text-right">Avg loss</th><th className="text-right">Commissions</th><th className="text-right">Max losing streak</th></tr></thead>
              <tbody>{sorted.map((r) => (
                <tr key={r.id} onClick={() => open(r.id)}
                  className={cx("cursor-pointer border-b border-ink-700/40 last:border-0 hover:bg-ink-800/60 [&>td]:px-4 [&>td]:py-2.5",
                    detail?.id === r.id && "bg-ink-800")}>
                  <td className="text-fog-100">{r.label}{r.label === "current configuration" && <Badge tone="brass" className="ml-2">active</Badge>}</td>
                  <td className="num text-right">{r.metrics.total_trades}</td>
                  <td className="num text-right">{pct(r.metrics.win_rate)}</td>
                  <td className="num text-right">{r.metrics.profit_factor == null ? "—" : num(r.metrics.profit_factor, 2)}</td>
                  <td className={cx("num text-right font-medium", tone(r.metrics.net_profit))}>{money(r.metrics.net_profit, "USD", true)}</td>
                  <td className="num text-right text-short-300">{pct(r.metrics.max_drawdown_pct, 2)}</td>
                  <td className="num text-right text-long-300">{money(r.metrics.avg_win)}</td>
                  <td className="num text-right text-short-300">{money(r.metrics.avg_loss)}</td>
                  <td className="num text-right text-fog-400">{money(r.metrics.total_commissions)}</td>
                  <td className="num text-right">{r.metrics.max_consecutive_losses}</td>
                </tr>))}</tbody>
            </table>
          </div>
        </Panel>
      )}

      {detail && m ? (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4 min-[1760px]:grid-cols-8">
            <Stat label="Net profit" value={money(m.net_profit, "USD", true)} valueClass={tone(m.net_profit)} sub={`${pct(m.return_pct, 2)} return`} accent={m.net_profit >= 0 ? "long" : "short"} />
            <Stat label="Profit factor" value={m.profit_factor == null ? "—" : num(m.profit_factor, 2)} />
            <Stat label="Win rate" value={pct(m.win_rate)} sub={`${m.winning_trades}W / ${m.losing_trades}L`} />
            <Stat label="Max drawdown" value={money(m.max_drawdown)} sub={pct(m.max_drawdown_pct, 2)} valueClass="text-short-300" />
            <Stat label="Expectancy" value={money(m.expectancy, "USD", true)} sub="per trade" />
            <Stat label="Avg win" value={money(m.avg_win)} valueClass="text-long-400" sub={<>avg loss <span className="text-short-300">{money(m.avg_loss)}</span></>} />
            <Stat label="Commissions" value={money(m.total_commissions)} />
            <Stat label="Avg hold" value={duration(m.avg_duration_s)} sub={`max ${m.max_consecutive_losses} losses in a row`} />
          </div>
          <div className="grid gap-4 xl:grid-cols-[1fr_360px]">
            <Panel title={`Equity · ${detail.label} · ${detail.symbol} ${detail.timeframe}`}>
              {curve.length > 1 ? <EquityChart points={curve} height={260} /> : <Empty title="No trades in this run" />}
            </Panel>
            <Panel title="Exit reasons">
              <ul className="space-y-2 text-[13px]">
                {Object.entries(m.exit_reasons).sort((a, b) => b[1] - a[1]).map(([k, v]) => (
                  <li key={k} className="flex items-center justify-between"><span className="text-fog-300">{k.replace(/_/g, " ")}</span>
                    <span className="num text-fog-100">{v}</span></li>))}
              </ul>
              <div className="mt-4 border-t border-ink-700/60 pt-3 text-xs text-fog-500">
                {m.bars} bars · {time(m.start, true)} → {time(m.end, true)}<br />Sharpe (per trade) {num(m.sharpe_per_trade, 2)} · largest loss {money(m.largest_loss)}
              </div>
            </Panel>
          </div>
        </>
      ) : !runs.length && <Empty title="No backtest selected">Run a backtest or pick a previous run below. At least one backtest is required before LIVE trading can be enabled.</Empty>}

      <Panel title="Previous runs" bodyClass="p-0">
        {history.length ? (
          <ul className="divide-y divide-ink-700/50">
            {history.map((h) => (
              <li key={h.id}>
                <button onClick={() => open(h.id)} className="flex w-full items-center gap-4 px-4 py-2.5 text-left text-[13px] hover:bg-ink-800/60">
                  <span className="num w-10 text-fog-600">#{h.id}</span>
                  <span className="w-36 text-fog-500">{time(h.created_at ?? null, true)}</span>
                  <span className="w-28 text-fog-100">{h.symbol} {h.timeframe}</span>
                  <span className="flex-1 truncate text-fog-400">{h.label}</span>
                  <span className="num w-16 text-right text-fog-400">{h.metrics.total_trades} tr</span>
                  <span className={cx("num w-24 text-right", tone(h.metrics.net_profit))}>{money(h.metrics.net_profit, "USD", true)}</span>
                </button>
              </li>))}
          </ul>
        ) : <div className="p-4"><Empty title="No runs yet" /></div>}
      </Panel>
    </div>
  );
}
