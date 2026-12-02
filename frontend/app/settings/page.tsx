"use client";

import { useEffect, useMemo, useState } from "react";
import { Badge, Button, Confirm, Field, NumberInput, Panel, Segmented, Select, TextInput, Toggle } from "@/components/ui";
import { api } from "@/lib/api";
import { useLive } from "@/lib/live";
import { cx } from "@/lib/format";
import type { BotSettings, StrategyInfo, Unit } from "@/lib/types";

const UNITS: { value: Unit; label: string }[] = [
  { value: "PIPS", label: "Pips" }, { value: "POINTS", label: "Points" }, { value: "CURRENCY", label: "Account currency" },
  { value: "BALANCE_PERCENT", label: "% of balance" }, { value: "ATR", label: "× ATR (adaptive)" },
];
const SESSIONS = ["ASIA", "LONDON", "NEW_YORK", "OFF_HOURS"];

type Path = (string | number)[];
function setIn<T>(obj: T, path: Path, value: unknown): T {
  const copy = structuredClone(obj) as Record<string | number, unknown>;
  let cur = copy as Record<string | number, unknown>;
  path.slice(0, -1).forEach((k) => { cur = cur[k] as Record<string | number, unknown>; });
  cur[path[path.length - 1]] = value;
  return copy as T;
}

export default function SettingsPage() {
  const { snap, notify, command } = useLive();
  const [saved, setSaved] = useState<BotSettings | null>(null);
  const [draft, setDraft] = useState<BotSettings | null>(null);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [strategies, setStrategies] = useState<StrategyInfo[]>([]);
  const [available, setAvailable] = useState<string[]>([]);
  const [newSymbol, setNewSymbol] = useState("");
  const [saving, setSaving] = useState(false);
  const [liveOpen, setLiveOpen] = useState(false);
  const [presets, setPresets] = useState<{ name: string; label: string; description: string }[]>([]);
  const [liveReq, setLiveReq] = useState<{ server_allows_live: boolean; backtests_run: number; bot_stopped: boolean; confirmation_phrase: string } | null>(null);

  const load = () => api.get<{ settings: BotSettings; warnings: string[] }>("/api/settings").then((r) => {
    setSaved(r.settings); setDraft(r.settings); setWarnings(r.warnings);
  });
  useEffect(() => {
    load().catch(() => undefined);
    api.get<StrategyInfo[]>("/api/strategies").then(setStrategies).catch(() => undefined);
    api.get<typeof presets>("/api/settings/presets").then(setPresets).catch(() => undefined);
    api.get<{ available: string[] }>("/api/symbols").then((r) => setAvailable(r.available)).catch(() => undefined);
  }, []);
  useEffect(() => { api.get<typeof liveReq>("/api/bot/live-requirements").then(setLiveReq).catch(() => undefined); }, [snap?.status, liveOpen]);

  const dirty = useMemo(() => JSON.stringify(saved) !== JSON.stringify(draft), [saved, draft]);
  if (!draft) return <div className="text-[13px] text-fog-500">Loading configuration…</div>;
  const set = (path: Path) => (v: unknown) => setDraft((d) => (d ? setIn(d, path, v) : d));
  const d = draft;

  const save = async () => {
    setSaving(true);
    try {
      const r = await api.put<{ settings: BotSettings; warnings: string[] }>("/api/settings", d);
      setSaved(r.settings); setDraft(r.settings); setWarnings(r.warnings);
      notify("ok", "Configuration saved and applied");
    } catch (e) { notify("err", (e as Error).message); } finally { setSaving(false); }
  };
  const applyPreset = async (name: string, label: string) => {
    try {
      const r = await api.post<{ settings: BotSettings; warnings: string[] }>("/api/settings/preset", { name });
      setSaved(r.settings); setDraft(r.settings); setWarnings(r.warnings);
      notify("ok", `Profile "${label}" applied`);
    } catch (e) { notify("err", (e as Error).message); }
  };
  const activePreset = d.strategy.min_confirmations === 1 && d.strategy.min_confidence === 40 ? "actif"
    : d.strategy.min_confirmations === 2 && d.strategy.min_confidence === 50 ? "equilibre"
    : d.strategy.min_confirmations === 2 && d.strategy.min_confidence === 60 ? "prudent" : "";
  const addSymbol = (s: string) => {
    s = s.trim().toUpperCase();
    if (s && !d.trading.symbols.includes(s)) set(["trading", "symbols"])([...d.trading.symbols, s]);
    setNewSymbol("");
  };

  return (
    <div className="space-y-4 pb-20">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[19px] font-semibold tracking-tight text-fog-100">Configuration</h1>
          <p className="text-[13px] text-fog-500">Changes apply to the running engine immediately after saving. Account mode is changed separately below.</p>
        </div>
        <Button tone="ghost" onClick={() => api.get<BotSettings>("/api/settings/defaults").then((def) => setDraft({ ...def, account_mode: d.account_mode }))}>
          Load defaults
        </Button>
      </div>

      <Panel title="Trading profile" right={<span className="text-xs text-fog-500">one click · keeps symbols, lots, TP/SL and risk limits</span>}>
        <div className="grid gap-3 md:grid-cols-3">
          {presets.map((p) => (
            <button key={p.name} type="button" onClick={() => applyPreset(p.name, p.label)}
              className={cx("rounded-[9px] border p-3.5 text-left transition-colors",
                activePreset === p.name ? "border-brass-400 bg-brass-900/50" : "border-ink-700 bg-ink-900 hover:border-fog-600")}>
              <div className="flex items-center justify-between">
                <span className="text-[14px] font-semibold text-fog-100">{p.label}</span>
                {activePreset === p.name && <Badge tone="brass">active</Badge>}
              </div>
              <p className="mt-1 text-xs leading-relaxed text-fog-400">{p.description}</p>
            </button>
          ))}
        </div>
        <p className="mt-3 text-xs text-fog-500">More trades is not more profit: each quick-profit win is small compared with a stop loss, so costs
          weigh more as frequency rises. Backtest each profile before using it.</p>
      </Panel>

      {!!warnings.length && (
        <div className="rounded-[10px] border border-brass-500/30 bg-brass-900/50 px-4 py-3 text-[13px] text-brass-300">
          {warnings.map((w) => <div key={w}>· {w}</div>)}
        </div>
      )}

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel title="Trading">
          <div className="space-y-4">
            <Field label="Symbols">
              <div className="flex flex-wrap items-center gap-1.5 rounded-[7px] border border-ink-700 bg-ink-900 p-1.5">
                {d.trading.symbols.map((s) => (
                  <span key={s} className="inline-flex items-center gap-1.5 rounded-[5px] bg-ink-750 px-2 py-1 text-xs text-fog-100">
                    {s}
                    <button type="button" className="text-fog-500 hover:text-short-400" aria-label={`Remove ${s}`}
                      onClick={() => set(["trading", "symbols"])(d.trading.symbols.filter((x) => x !== s))}>×</button>
                  </span>
                ))}
                <input list="symbols-list" value={newSymbol} placeholder="Add symbol…" onChange={(e) => setNewSymbol(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); addSymbol(newSymbol); } }}
                  onBlur={() => newSymbol && addSymbol(newSymbol)}
                  className="h-7 min-w-[120px] flex-1 bg-transparent px-1.5 text-[13px] text-fog-100 placeholder:text-fog-600 focus:outline-none" />
                <datalist id="symbols-list">{available.map((s) => <option key={s} value={s} />)}</datalist>
              </div>
            </Field>
            <div className="grid grid-cols-2 gap-4 md:grid-cols-3">
              <Field label="Timeframe"><Segmented value={d.trading.timeframe} onChange={set(["trading", "timeframe"])} options={["M1", "M5", "M15"].map((v) => ({ value: v, label: v }))} /></Field>
              <Field label="Lot size"><NumberInput value={d.trading.lot_size} onChange={set(["trading", "lot_size"])} step={0.01} suffix="lots" /></Field>
              <Field label="Max lot (hard cap)"><NumberInput value={d.trading.max_lot} onChange={set(["trading", "max_lot"])} step={0.01} suffix="lots" /></Field>
              <Field label="Max positions"><NumberInput value={d.trading.max_positions} onChange={set(["trading", "max_positions"])} step={1} /></Field>
              <Field label="Per symbol"><NumberInput value={d.trading.max_positions_per_symbol} onChange={set(["trading", "max_positions_per_symbol"])} step={1} /></Field>
              <Field label="Max trades / day"><NumberInput value={d.trading.max_trades_per_day} onChange={set(["trading", "max_trades_per_day"])} step={1} /></Field>
              <Field label="Loop interval" hint="engine cycle"><NumberInput value={d.trading.loop_interval_ms} onChange={set(["trading", "loop_interval_ms"])} step={100} suffix="ms" /></Field>
              <Field label="Max deviation"><NumberInput value={d.trading.deviation_points} onChange={set(["trading", "deviation_points"])} step={1} suffix="pts" /></Field>
              <Field label="Cooldown after close"><NumberInput value={d.trading.cooldown_after_close_s} onChange={set(["trading", "cooldown_after_close_s"])} step={5} suffix="sec" /></Field>
            </div>
            <div className="divide-y divide-ink-700/60 border-t border-ink-700/60 pt-2">
              <Toggle checked={d.trading.auto_lot} onChange={set(["trading", "auto_lot"])} label="Automatic lot sizing"
                hint="Volume sized so that the SL loses at most the risk % below (never increased after losses)." />
              {d.trading.auto_lot && (
                <div className="py-3"><Field label="Risk per trade"><NumberInput value={d.trading.risk_per_trade_pct} onChange={set(["trading", "risk_per_trade_pct"])} step={0.1} suffix="%" /></Field></div>
              )}
              <Toggle checked={d.trading.allow_reentry_same_bar} onChange={set(["trading", "allow_reentry_same_bar"])} label="Allow re-entry on the same bar"
                hint="Off = at most one entry per symbol per closed bar (avoids churning on one signal)." />
            </div>
          </div>
        </Panel>

        <Panel title="Take profit · stop loss">
          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-4">
              <Field label="Stop loss (mandatory)"><NumberInput value={d.exits.sl_value} onChange={set(["exits", "sl_value"])} step={0.1} /></Field>
              <Field label="SL unit"><Select value={d.exits.sl_unit} onChange={set(["exits", "sl_unit"])} options={UNITS} /></Field>
              <Field label="Take profit"><NumberInput value={d.exits.tp_value} onChange={set(["exits", "tp_value"])} step={0.1} /></Field>
              <Field label="TP unit"><Select value={d.exits.tp_unit} onChange={set(["exits", "tp_unit"])} options={UNITS} /></Field>
            </div>
            <Toggle checked={d.exits.tp_enabled} onChange={set(["exits", "tp_enabled"])} label="Broker-side take profit" hint="Placed on the order; SL is always placed." />

            <div className="rounded-[9px] border border-brass-500/30 bg-brass-900/30 p-3.5">
              <Toggle checked={d.exits.quick_profit_enabled} onChange={set(["exits", "quick_profit_enabled"])}
                label={<span className="font-medium text-brass-300">Quick profit closing</span>}
                hint="Close as soon as NET profit (after spread, commission both sides and swap) reaches the target." />
              <div className="mt-3 grid grid-cols-2 gap-4">
                <Field label="Minimum net profit"><NumberInput value={d.exits.quick_profit_min_net} onChange={set(["exits", "quick_profit_min_net"])} step={0.05} suffix={snap?.account?.currency ?? "USD"} /></Field>
                <Field label="Slippage buffer" hint="extra cushion"><NumberInput value={d.exits.quick_profit_buffer} onChange={set(["exits", "quick_profit_buffer"])} step={0.01} suffix={snap?.account?.currency ?? "USD"} /></Field>
              </div>
              <Toggle checked={d.exits.include_exit_commission} onChange={set(["exits", "include_exit_commission"])} label="Include closing commission"
                hint="Counts the exit-side commission before deciding the trade is in profit." />
            </div>
          </div>
        </Panel>

        <Panel title="Position management">
          <div className="divide-y divide-ink-700/60">
            <div className="pb-3">
              <Toggle checked={d.exits.breakeven_enabled} onChange={set(["exits", "breakeven_enabled"])} label="Break-even" hint="Move SL to entry + offset once in profit." />
              <div className="mt-2 grid grid-cols-2 gap-4">
                <Field label="Trigger"><NumberInput value={d.exits.breakeven_trigger_points} onChange={set(["exits", "breakeven_trigger_points"])} step={5} suffix="pts" /></Field>
                <Field label="Offset"><NumberInput value={d.exits.breakeven_offset_points} onChange={set(["exits", "breakeven_offset_points"])} step={1} suffix="pts" /></Field>
              </div>
            </div>
            <div className="py-3">
              <Toggle checked={d.exits.trailing_enabled} onChange={set(["exits", "trailing_enabled"])} label="Trailing stop" hint="SL follows price; it only ever tightens." />
              <div className="mt-2 grid grid-cols-3 gap-4">
                <Field label="Start"><NumberInput value={d.exits.trailing_start_points} onChange={set(["exits", "trailing_start_points"])} step={5} suffix="pts" /></Field>
                <Field label="Distance"><NumberInput value={d.exits.trailing_distance_points} onChange={set(["exits", "trailing_distance_points"])} step={5} suffix="pts" /></Field>
                <Field label="Step"><NumberInput value={d.exits.trailing_step_points} onChange={set(["exits", "trailing_step_points"])} step={1} suffix="pts" /></Field>
              </div>
            </div>
            <div className="pt-3">
              <Toggle checked={d.exits.time_exit_enabled} onChange={set(["exits", "time_exit_enabled"])} label="Time-based exit" hint="Close positions open longer than the limit." />
              <div className="mt-2 w-1/2"><Field label="Max duration"><NumberInput value={d.exits.max_trade_duration_min} onChange={set(["exits", "max_trade_duration_min"])} step={1} suffix="min" /></Field></div>
            </div>
          </div>
        </Panel>

        <Panel title="Strategies">
          <div className="space-y-4">
            <Field label="Mode">
              <Segmented value={d.strategy.mode} onChange={set(["strategy", "mode"])} options={[
                { value: "SINGLE", label: "Single" }, { value: "COMBINED", label: "Weighted vote" },
                { value: "CONFIRMATION", label: "Confirmation" }, { value: "AUTO", label: "Auto (regime)" }]} />
            </Field>
            <p className="text-xs text-fog-500">
              {{ SINGLE: "One strategy decides alone.", COMBINED: "Weighted sum of all enabled strategy votes must clearly favour one side.",
                CONFIRMATION: "At least N enabled strategies agree and none oppose.",
                AUTO: "Strategy set chosen from the detected regime (trending / ranging / quiet / volatile), 2 must agree." }[d.strategy.mode]}
            </p>
            <div className="grid grid-cols-2 gap-4">
              {d.strategy.mode === "SINGLE" ? (
                <Field label="Strategy"><Select value={d.strategy.single_strategy} onChange={set(["strategy", "single_strategy"])}
                  options={strategies.map((s) => ({ value: s.name, label: s.label }))} /></Field>
              ) : (
                <Field label="Min confirmations"><NumberInput value={d.strategy.min_confirmations} onChange={set(["strategy", "min_confirmations"])} step={1} /></Field>
              )}
              <Field label="Min confidence" hint="heuristic score, not a probability"><NumberInput value={d.strategy.min_confidence} onChange={set(["strategy", "min_confidence"])} step={1} suffix="/100" /></Field>
            </div>
            <div className={cx("divide-y divide-ink-700/50 rounded-[8px] border border-ink-700", d.strategy.mode === "SINGLE" || d.strategy.mode === "AUTO" ? "opacity-50" : "")}>
              {strategies.map((s) => {
                const on = d.strategy.enabled.includes(s.name);
                return (
                  <div key={s.name} className="flex items-center gap-3 px-3 py-2">
                    <div className="flex-1">
                      <Toggle checked={on} label={s.label} hint={s.description}
                        onChange={(v) => set(["strategy", "enabled"])(v ? [...d.strategy.enabled, s.name] : d.strategy.enabled.filter((x) => x !== s.name))} />
                    </div>
                    <div className="w-24 shrink-0" title="Vote weight">
                      <NumberInput value={d.strategy.weights[s.name] ?? 1} step={0.1}
                        onChange={(v) => set(["strategy", "weights"])({ ...d.strategy.weights, [s.name]: v })} suffix="w" />
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </Panel>

        <Panel title="Risk management" right={<Button size="sm" onClick={() => command("/api/bot/risk/reset", undefined, "Risk counters reset")}>Reset suspension</Button>}>
          <div className="grid grid-cols-2 gap-4 md:grid-cols-3">
            <Field label="Max daily loss"><NumberInput value={d.risk.max_daily_loss} onChange={set(["risk", "max_daily_loss"])} step={10} suffix={snap?.account?.currency ?? "USD"} /></Field>
            <Field label="Max daily loss %"><NumberInput value={d.risk.max_daily_loss_pct} onChange={set(["risk", "max_daily_loss_pct"])} step={0.5} suffix="%" /></Field>
            <Field label="Max drawdown"><NumberInput value={d.risk.max_drawdown_pct} onChange={set(["risk", "max_drawdown_pct"])} step={0.5} suffix="%" /></Field>
            <Field label="Max risk / trade"><NumberInput value={d.risk.max_risk_per_trade_pct} onChange={set(["risk", "max_risk_per_trade_pct"])} step={0.1} suffix="%" /></Field>
            <Field label="Max consecutive losses"><NumberInput value={d.risk.max_consecutive_losses} onChange={set(["risk", "max_consecutive_losses"])} step={1} /></Field>
            <Field label="Max spread"><NumberInput value={d.risk.max_spread_points} onChange={set(["risk", "max_spread_points"])} step={1} suffix="pts" /></Field>
            <Field label="Max spread / ATR"><NumberInput value={d.risk.max_spread_atr_ratio} onChange={set(["risk", "max_spread_atr_ratio"])} step={0.05} suffix="×" /></Field>
            <Field label="Min margin level"><NumberInput value={d.risk.min_margin_level_pct} onChange={set(["risk", "min_margin_level_pct"])} step={50} suffix="%" /></Field>
            <Field label="Min reward : risk" hint="0 = off"><NumberInput value={d.risk.min_reward_risk} onChange={set(["risk", "min_reward_risk"])} step={0.1} /></Field>
          </div>
          <div className="mt-4">
            <div className="label mb-2">Per-symbol spread limits (points)</div>
            <div className="flex flex-wrap gap-2">
              {d.trading.symbols.map((s) => (
                <div key={s} className="flex w-40 items-center gap-2">
                  <span className="w-16 text-xs text-fog-400">{s}</span>
                  <NumberInput value={d.risk.spread_overrides[s] ?? d.risk.max_spread_points} step={1}
                    onChange={(v) => set(["risk", "spread_overrides"])({ ...d.risk.spread_overrides, [s]: v })} />
                </div>
              ))}
            </div>
          </div>
          <p className="mt-4 text-xs text-fog-500">Hard rules: no martingale, no volume increase after losses, no averaging into losing positions, lot never above the cap.</p>
        </Panel>

        <Panel title="Market filters">
          <div className="space-y-4">
            <Field label="Allowed sessions (UTC)">
              <div className="flex flex-wrap gap-1.5">
                {SESSIONS.map((s) => {
                  const on = d.filters.allowed_sessions.includes(s);
                  return (
                    <button key={s} type="button" onClick={() => set(["filters", "allowed_sessions"])(on ? d.filters.allowed_sessions.filter((x) => x !== s) : [...d.filters.allowed_sessions, s])}
                      className={cx("rounded-[6px] border px-2.5 py-1.5 text-xs tracking-wide", on ? "border-brass-500/60 bg-brass-900/60 text-brass-300" : "border-ink-700 text-fog-500")}>
                      {s.replace("_", " ")}</button>);
                })}
              </div>
            </Field>
            <div className="divide-y divide-ink-700/60">
              <Toggle checked={d.filters.news_volatility_filter} onChange={set(["filters", "news_volatility_filter"])} label="Abnormal volatility filter"
                hint="Pause entries when a recent bar range exceeds the ATR multiple (typical of news releases)." />
              <Toggle checked={d.filters.avoid_low_liquidity} onChange={set(["filters", "avoid_low_liquidity"])} label="Avoid low liquidity" hint="Skip when tick volume collapses vs its recent median." />
            </div>
            <div className="w-1/2"><Field label="Abnormal range"><NumberInput value={d.filters.abnormal_range_atr} onChange={set(["filters", "abnormal_range_atr"])} step={0.5} suffix="× ATR" /></Field></div>
            <div>
              <div className="mb-2 flex items-center justify-between">
                <span className="label">News blackout windows (UTC)</span>
                <Button size="sm" onClick={() => {
                  const start = new Date(); start.setUTCMinutes(0, 0, 0);
                  const end = new Date(start.getTime() + 3600_000);
                  set(["filters", "news_blackouts"])([...d.filters.news_blackouts, { start: start.toISOString(), end: end.toISOString(), label: "High-impact news", symbols: [] }]);
                }}>Add window</Button>
              </div>
              {d.filters.news_blackouts.map((w, i) => (
                <div key={i} className="mb-2 grid grid-cols-[1fr_1fr_1fr_auto] items-center gap-2">
                  <TextInput type="datetime-local" value={w.start.slice(0, 16)} onChange={(e) => set(["filters", "news_blackouts", i, "start"])(e.target.value + ":00Z")} />
                  <TextInput type="datetime-local" value={w.end.slice(0, 16)} onChange={(e) => set(["filters", "news_blackouts", i, "end"])(e.target.value + ":00Z")} />
                  <TextInput value={w.label} onChange={(e) => set(["filters", "news_blackouts", i, "label"])(e.target.value)} />
                  <Button size="sm" tone="ghost" onClick={() => set(["filters", "news_blackouts"])(d.filters.news_blackouts.filter((_, j) => j !== i))}>Remove</Button>
                </div>
              ))}
              {!d.filters.news_blackouts.length && <p className="text-xs text-fog-500">No scheduled windows. MT5 has no economic-calendar API in Python — add release times here.</p>}
            </div>
          </div>
        </Panel>

        <Panel title="Account mode" right={<Badge tone={snap?.account_mode === "LIVE" ? "short" : "info"}>{snap?.account_mode ?? "DEMO"}</Badge>}>
          <p className="text-[13px] text-fog-400">The bot starts in <b className="text-fog-100">DEMO</b> mode and refuses to trade a real account while in DEMO.
            LIVE requires the server flag <span className="num text-fog-300">SCALPBOT_ALLOW_LIVE_TRADING=true</span>, at least one backtest, a stopped bot and typed confirmation.</p>
          <ul className="mt-3 space-y-1.5 text-xs">
            <Req ok={!!liveReq?.server_allows_live} text="Server allows live trading" />
            <Req ok={(liveReq?.backtests_run ?? 0) > 0} text={`Backtest completed (${liveReq?.backtests_run ?? 0} runs)`} />
            <Req ok={!!liveReq?.bot_stopped} text="Bot is stopped" />
          </ul>
          <div className="mt-4 flex gap-2">
            {snap?.account_mode === "LIVE"
              ? <Button onClick={() => command("/api/bot/account-mode", { mode: "DEMO" }, "Switched to DEMO")}>Switch back to DEMO</Button>
              : <Button tone="danger" onClick={() => setLiveOpen(true)}>Enable LIVE trading…</Button>}
          </div>
        </Panel>
      </div>

      <div className={cx("fixed bottom-0 left-0 right-0 z-30 border-t border-ink-700 bg-ink-900/95 backdrop-blur transition-transform lg:left-[224px]",
        dirty ? "translate-y-0" : "invisible translate-y-full")}>
        <div className="mx-auto flex max-w-[1600px] items-center justify-end gap-3 px-6 py-3">
          <span className="mr-auto text-[13px] text-brass-300">Unsaved changes</span>
          <Button tone="ghost" onClick={() => setDraft(saved)}>Discard</Button>
          <Button tone="primary" onClick={save} disabled={saving}>{saving ? "Saving…" : "Save & apply"}</Button>
        </div>
      </div>

      <Confirm open={liveOpen} onClose={() => setLiveOpen(false)} title="Enable LIVE trading with real money"
        requireText={liveReq?.confirmation_phrase ?? "ENABLE LIVE TRADING"} confirmLabel="Enable LIVE"
        body={<>Real orders will be sent to a real-money account. Losses are possible and past backtest or demo results do not guarantee future performance.
          Verify every risk limit before starting the bot.</>}
        onConfirm={() => command("/api/bot/account-mode", { mode: "LIVE", confirmation: liveReq?.confirmation_phrase }, "LIVE mode enabled")} />
    </div>
  );
}

function Req({ ok, text }: { ok: boolean; text: string }) {
  return <li className={cx("flex items-center gap-2", ok ? "text-long-400" : "text-fog-500")}>
    <span className={cx("inline-block h-1.5 w-1.5 rounded-full", ok ? "bg-long-400" : "bg-fog-600")} />{text}</li>;
}
