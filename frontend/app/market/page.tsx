"use client";

import { useEffect, useMemo, useState } from "react";
import { CandleChart, type CandleData, type Marker } from "@/components/charts";
import { Badge, Meter, Panel, Segmented, SideTag, Toggle } from "@/components/ui";
import { api } from "@/lib/api";
import { useLive } from "@/lib/live";
import { cx, num, price } from "@/lib/format";
import type { StrategyInfo } from "@/lib/types";

type CandleResp = { candles: CandleData; markers: Marker[] };

const trendTone = (t?: string) => (t === "UP" || t === "BULLISH" ? "long" : t === "DOWN" || t === "BEARISH" ? "short" : "neutral");

export default function Market() {
  const { snap, tradeEvents } = useLive();
  const symbols = snap?.engine.symbols ?? [];
  const [symbol, setSymbol] = useState<string>("");
  const [tf, setTf] = useState<string>("");
  const [data, setData] = useState<CandleResp | null>(null);
  const [overlays, setOverlays] = useState({ ema: true, bb: true, vwap: false });
  const [strategies, setStrategies] = useState<Record<string, StrategyInfo>>({});

  useEffect(() => { if (!symbol && symbols.length) setSymbol(symbols[0]); }, [symbols, symbol]);
  useEffect(() => { if (!tf && snap) setTf(snap.engine.timeframe); }, [snap, tf]);
  useEffect(() => {
    api.get<StrategyInfo[]>("/api/strategies").then((l) => setStrategies(Object.fromEntries(l.map((s) => [s.name, s])))).catch(() => undefined);
  }, []);
  useEffect(() => {
    if (!symbol || !tf) return;
    let alive = true;
    const load = () => api.get<CandleResp>(`/api/market/${symbol}/candles?timeframe=${tf}&count=400`)
      .then((d) => alive && setData(d)).catch(() => undefined);
    load();
    const t = setInterval(load, 3000);
    return () => { alive = false; clearInterval(t); };
  }, [symbol, tf, tradeEvents]);

  const a = snap?.analysis[symbol];
  const diag = snap?.diagnostics?.[symbol];
  const ctx = a?.context;
  const ev = a?.evaluation;
  const digits = a?.digits ?? 5;
  const levels = useMemo(() => {
    const l: { price: number; color: string; title: string }[] = [];
    ctx?.supports.slice(0, 2).forEach((p) => l.push({ price: p, color: "rgba(61,220,151,.45)", title: "S" }));
    ctx?.resistances.slice(0, 2).forEach((p) => l.push({ price: p, color: "rgba(255,107,94,.45)", title: "R" }));
    snap?.positions.filter((p) => p.symbol === symbol).forEach((p) => {
      l.push({ price: p.entry_price, color: "#B4BAC4", title: `#${p.ticket}` });
      if (p.sl) l.push({ price: p.sl, color: "#FF6B5E", title: "SL" });
      if (p.tp) l.push({ price: p.tp, color: "#3DDC97", title: "TP" });
    });
    return l;
  }, [ctx?.supports, ctx?.resistances, snap?.positions, symbol]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[19px] font-semibold tracking-tight text-fog-100">Market analysis</h1>
          <p className="text-[13px] text-fog-500">Live indicators, market context and strategy votes computed on closed bars.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Segmented value={symbol} onChange={setSymbol} options={symbols.map((s) => ({ value: s, label: s }))} />
          <Segmented value={tf} onChange={setTf} options={["M1", "M5", "M15"].map((v) => ({ value: v, label: v }))} />
        </div>
      </div>

      <div className="grid gap-4 xl:grid-cols-[1fr_340px]">
        <Panel title={<span className="flex items-center gap-2">{symbol} · {tf}
          <span className="num normal-case tracking-normal text-fog-300">{price(a?.bid, digits)} / {price(a?.ask, digits)}</span></span>}
          right={<div className="flex items-center gap-3 text-xs">
            {(["ema", "bb", "vwap"] as const).map((k) => (
              <button key={k} onClick={() => setOverlays((o) => ({ ...o, [k]: !o[k] }))}
                className={cx("flex items-center gap-1.5 uppercase tracking-wider", overlays[k] ? "text-fog-100" : "text-fog-600")}>
                <span className={cx("h-[2px] w-3", k === "ema" ? "bg-brass-400" : k === "bb" ? "bg-fog-400" : "bg-[#C792EA]")} />
                {k === "ema" ? "EMA 9/21" : k === "bb" ? "Bollinger" : "VWAP"}
              </button>))}
          </div>} bodyClass="p-2">
          <CandleChart data={data?.candles ?? null} markers={data?.markers ?? []} digits={digits} levels={levels} overlays={overlays} />
        </Panel>

        <div className="space-y-4">
          <Panel title="Signal" right={ev?.signal ? <Badge tone="brass">actionable</Badge> : <Badge>watching</Badge>}>
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-3">
                {ev && ev.direction !== "NONE" ? <SideTag side={ev.direction} /> : <span className="text-[13px] text-fog-500">No consensus</span>}
                <span className="text-xs text-fog-500">{ev?.active_strategies.length ?? 0} strategies active</span>
              </div>
              <div className="text-right">
                <div className="label">Confidence</div>
                <div className="num text-[22px] leading-none text-brass-300">{num(ev?.confidence, 0)}</div>
              </div>
            </div>
            <Meter className="mt-3" value={ev?.confidence ?? 0} tone={ctx?.tradable ? "brass" : "short"} />
            {ev?.rejected_reason && ev.direction !== "NONE" && <p className="mt-2 text-xs text-brass-300">{ev.rejected_reason}</p>}
            <p className="mt-2 text-2xs text-fog-600">Heuristic quality score combining agreement, strength, market quality and trend alignment — not a win probability.</p>
          </Panel>

          <Panel title="Strategy votes" bodyClass="p-0">
            <ul className="divide-y divide-ink-700/50">
              {Object.entries(ev?.votes ?? {}).map(([name, v]) => (
                <li key={name} className="px-4 py-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[13px] text-fog-100">{strategies[name]?.label ?? name}</span>
                    <span className={cx("num text-2xs font-semibold tracking-wider",
                      v.direction === "BUY" ? "text-long-400" : v.direction === "SELL" ? "text-short-400" : "text-fog-600")}>
                      {v.direction === "NONE" ? "—" : `${v.direction} ${(v.strength * 100).toFixed(0)}`}</span>
                  </div>
                  {v.reason && <div className="mt-0.5 text-xs text-fog-500">{v.reason}</div>}
                </li>
              ))}
            </ul>
          </Panel>
        </div>
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <Panel title={`Why no trade · last ${diag?.bars ?? 0} bars`} className="lg:col-span-3"
          right={diag && <Badge tone={diag.traded ? "long" : "brass"}>{diag.traded} trade{diag.traded === 1 ? "" : "s"} opened</Badge>}>
          {diag?.reasons.length ? (
            <div className="grid gap-x-8 gap-y-2.5 md:grid-cols-2 xl:grid-cols-3">
              {diag.reasons.map((r) => (
                <div key={r.reason}>
                  <div className="mb-1 flex justify-between text-xs">
                    <span className={r.reason === "Trade opened" ? "text-long-400" : "text-fog-300"}>{r.reason}</span>
                    <span className="num text-fog-400">{r.pct.toFixed(0)}% · {r.count}</span>
                  </div>
                  <Meter value={r.pct} tone={r.reason === "Trade opened" ? "long" : "brass"} />
                </div>
              ))}
            </div>
          ) : <p className="text-xs text-fog-500">Collected while the engine runs: one entry per closed bar.</p>}
          {diag?.last && <p className="mt-3 text-xs text-fog-500">Latest bar: <span className="text-fog-300">{diag.last}</span>.
            Too selective? Configuration → Trading profile → Équilibré or Actif.</p>}
        </Panel>

        <Panel title="Market context" right={ctx && (ctx.tradable ? <Badge tone="long">tradable</Badge> : <Badge tone="short">blocked</Badge>)}>
          {ctx ? (
            <dl className="grid grid-cols-2 gap-x-4 gap-y-3 text-[13px]">
              <Item k="Trend"><Badge tone={trendTone(ctx.trend)}>{ctx.trend}</Badge> <span className="num text-xs text-fog-500">ADX {num(ctx.trend_strength, 0)}</span></Item>
              <Item k="Regime"><Badge tone="info">{ctx.regime}</Badge></Item>
              <Item k="Structure"><Badge tone={trendTone(ctx.structure)}>{ctx.structure}</Badge></Item>
              <Item k="Momentum"><Badge tone={trendTone(ctx.momentum)}>{ctx.momentum}</Badge></Item>
              <Item k="Volatility">{ctx.volatility} <span className="num text-xs text-fog-500">p{num(ctx.atr_percentile, 0)}</span></Item>
              <Item k="ATR"><span className="num">{num(ctx.atr_points, 0)} pts</span></Item>
              <Item k="Spread"><span className="num">{num(ctx.spread_points, 0)} pts</span> <span className="num text-xs text-fog-500">{num(ctx.spread_atr_ratio, 2)}×ATR</span></Item>
              <Item k="Liquidity">{ctx.liquidity} <span className="num text-xs text-fog-500">{num(ctx.volume_ratio, 2)}×</span></Item>
              <Item k="Session">{ctx.sessions.join(" · ")}</Item>
              <Item k="Reversal risk"><span className={ctx.reversal_risk === "NONE" ? "text-fog-400" : "text-brass-300"}>{ctx.reversal_risk.replace("_", " ")}</span></Item>
              <Item k="Market quality"><span className="num">{num(ctx.quality_score, 0)}</span>/100</Item>
              <Item k="News">{ctx.news_risk ? <span className="text-short-300">{ctx.news_reason}</span> : <span className="text-fog-400">clear</span>}</Item>
            </dl>
          ) : <p className="text-xs text-fog-500">{a?.error ?? "Waiting for data…"}</p>}
        </Panel>

        <Panel title="Indicators">
          <dl className="grid grid-cols-2 gap-x-4 gap-y-3 text-[13px]">
            {[["EMA 9", "ema_fast"], ["EMA 21", "ema_slow"], ["EMA 50", "ema_trend"], ["VWAP", "vwap"], ["BB upper", "bb_upper"],
              ["BB lower", "bb_lower"], ["MACD", "macd"], ["MACD hist", "macd_hist"]].map(([k, f]) => (
              <Item key={f} k={k}><span className="num">{a?.indicators?.[f] != null ? (f.startsWith("macd") ? (a.indicators[f] as number).toExponential(2) : price(a.indicators[f] as number, digits)) : "—"}</span></Item>
            ))}
          </dl>
          <div className="mt-4">
            <div className="mb-1.5 flex justify-between text-xs"><span className="text-fog-400">RSI 14</span><span className="num text-fog-100">{num(ctx?.rsi, 1)}</span></div>
            <div className="relative h-[5px] rounded-full bg-ink-700">
              <span className="absolute inset-y-0 left-[30%] right-[30%] bg-ink-600" />
              <span className="absolute top-[-3px] h-[11px] w-[3px] rounded bg-brass-400 transition-all" style={{ left: `calc(${ctx?.rsi ?? 50}% - 1px)` }} />
            </div>
          </div>
        </Panel>

        <Panel title="Levels & filters">
          <div className="grid grid-cols-2 gap-4 text-[13px]">
            <div><div className="label mb-1.5">Resistance</div>
              {(ctx?.resistances ?? []).map((p) => <div key={p} className="num text-short-300">{price(p, digits)}</div>)}
              {!ctx?.resistances.length && <div className="text-xs text-fog-600">none nearby</div>}</div>
            <div><div className="label mb-1.5">Support</div>
              {(ctx?.supports ?? []).map((p) => <div key={p} className="num text-long-300">{price(p, digits)}</div>)}
              {!ctx?.supports.length && <div className="text-xs text-fog-600">none nearby</div>}</div>
          </div>
          <div className="mt-4 border-t border-ink-700/60 pt-3">
            <div className="label mb-2">Trade blockers</div>
            {ctx?.blockers.length ? (
              <ul className="space-y-1 text-xs text-short-300">{ctx.blockers.map((b) => <li key={b}>· {b}</li>)}</ul>
            ) : <p className="text-xs text-long-400">No blockers — conditions acceptable for entries.</p>}
          </div>
          <div className="mt-3"><Toggle checked={overlays.vwap} onChange={(v) => setOverlays((o) => ({ ...o, vwap: v }))} label="Show VWAP on chart" /></div>
        </Panel>
      </div>
    </div>
  );
}

function Item({ k, children }: { k: string; children: React.ReactNode }) {
  return <div><dt className="label mb-1">{k}</dt><dd className="text-fog-100">{children}</dd></div>;
}
