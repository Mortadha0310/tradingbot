"use client";

import { useEffect, useRef } from "react";
import {
  ColorType, CrosshairMode, LineStyle, createChart, type IChartApi, type ISeriesApi, type SeriesMarker, type Time,
  type UTCTimestamp,
} from "lightweight-charts";

const base = {
  layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: "#667080",
    fontFamily: "IBM Plex Mono, monospace", fontSize: 11, attributionLogo: false },
  grid: { vertLines: { color: "rgba(255,255,255,0.035)" }, horzLines: { color: "rgba(255,255,255,0.035)" } },
  rightPriceScale: { borderColor: "#1F2630" },
  timeScale: { borderColor: "#1F2630", timeVisible: true, secondsVisible: false },
  crosshair: { mode: CrosshairMode.Normal,
    vertLine: { color: "#4B5361", labelBackgroundColor: "#1F2630" },
    horzLine: { color: "#4B5361", labelBackgroundColor: "#1F2630" } },
};

function useChart(height: number) {
  const ref = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  useEffect(() => {
    if (!ref.current) return;
    const c = createChart(ref.current, { ...base, height, width: ref.current.clientWidth });
    chart.current = c;
    const ro = new ResizeObserver(([e]) => c.applyOptions({ width: e.contentRect.width }));
    ro.observe(ref.current);
    return () => { ro.disconnect(); c.remove(); chart.current = null; };
  }, [height]);
  return { ref, chart };
}

export interface CandleData {
  time: number[]; open: number[]; high: number[]; low: number[]; close: number[];
  ema_fast: (number | null)[]; ema_slow: (number | null)[]; bb_upper: (number | null)[]; bb_lower: (number | null)[];
  vwap: (number | null)[];
}
export interface Marker { time: number; price: number; kind: "entry" | "exit"; side: "BUY" | "SELL"; net: number | null }

export function CandleChart({ data, markers, digits, levels, overlays, height = 440 }: {
  data: CandleData | null; markers: Marker[]; digits: number; height?: number;
  levels?: { price: number; color: string; title: string }[];
  overlays: { ema: boolean; bb: boolean; vwap: boolean };
}) {
  const { ref, chart } = useChart(height);
  const s = useRef<Record<string, ISeriesApi<"Candlestick"> | ISeriesApi<"Line">>>({});
  const priceLines = useRef<ReturnType<ISeriesApi<"Candlestick">["createPriceLine"]>[]>([]);
  const fitted = useRef(false);

  useEffect(() => {
    const c = chart.current;
    if (!c) return;
    const fmt = { type: "price" as const, precision: digits, minMove: Math.pow(10, -digits) };
    s.current = {
      candles: c.addCandlestickSeries({ upColor: "#3DDC97", downColor: "#FF6B5E", borderVisible: false,
        wickUpColor: "#3DDC97", wickDownColor: "#FF6B5E", priceFormat: fmt }),
      emaFast: c.addLineSeries({ color: "#EDB450", lineWidth: 1, priceLineVisible: false, lastValueVisible: false, priceFormat: fmt }),
      emaSlow: c.addLineSeries({ color: "#6CA8FF", lineWidth: 1, priceLineVisible: false, lastValueVisible: false, priceFormat: fmt }),
      bbU: c.addLineSeries({ color: "rgba(180,186,196,.28)", lineWidth: 1, lineStyle: LineStyle.Dashed, priceLineVisible: false, lastValueVisible: false, priceFormat: fmt }),
      bbL: c.addLineSeries({ color: "rgba(180,186,196,.28)", lineWidth: 1, lineStyle: LineStyle.Dashed, priceLineVisible: false, lastValueVisible: false, priceFormat: fmt }),
      vwap: c.addLineSeries({ color: "#C792EA", lineWidth: 1, lineStyle: LineStyle.Dotted, priceLineVisible: false, lastValueVisible: false, priceFormat: fmt }),
    };
    fitted.current = false;
    return () => { s.current = {}; };
  }, [chart, digits]);

  useEffect(() => {
    const ss = s.current;
    if (!data || !ss.candles) return;
    const t = data.time.map((x) => x as UTCTimestamp);
    (ss.candles as ISeriesApi<"Candlestick">).setData(t.map((time, i) => ({ time, open: data.open[i], high: data.high[i], low: data.low[i], close: data.close[i] })));
    const line = (arr: (number | null)[], on: boolean) => on ? t.map((time, i) => arr[i] == null ? { time } : { time, value: arr[i] as number }) : [];
    (ss.emaFast as ISeriesApi<"Line">).setData(line(data.ema_fast, overlays.ema));
    (ss.emaSlow as ISeriesApi<"Line">).setData(line(data.ema_slow, overlays.ema));
    (ss.bbU as ISeriesApi<"Line">).setData(line(data.bb_upper, overlays.bb));
    (ss.bbL as ISeriesApi<"Line">).setData(line(data.bb_lower, overlays.bb));
    (ss.vwap as ISeriesApi<"Line">).setData(line(data.vwap, overlays.vwap));
    const tf = t.length > 1 ? t[1] - t[0] : 60;
    const ms: SeriesMarker<Time>[] = markers
      .map((m) => ({ ...m, time: (Math.floor(m.time / tf) * tf) as UTCTimestamp }))
      .sort((a, b) => a.time - b.time)
      .map((m) => m.kind === "entry"
        ? { time: m.time, position: m.side === "BUY" ? "belowBar" : "aboveBar", color: m.side === "BUY" ? "#3DDC97" : "#FF6B5E",
            shape: m.side === "BUY" ? "arrowUp" : "arrowDown", text: m.side }
        : { time: m.time, position: "inBar", color: (m.net ?? 0) >= 0 ? "#7DEBB9" : "#FF9A90", shape: "circle",
            text: m.net != null ? (m.net >= 0 ? "+" : "") + m.net.toFixed(2) : "" });
    (ss.candles as ISeriesApi<"Candlestick">).setMarkers(ms);
    if (!fitted.current && chart.current) {
      chart.current.timeScale().setVisibleLogicalRange({ from: Math.max(0, t.length - 140), to: t.length + 4 });
      fitted.current = true;
    }
  }, [data, markers, overlays, chart]);

  useEffect(() => {
    const candles = s.current.candles as ISeriesApi<"Candlestick"> | undefined;
    if (!candles) return;
    priceLines.current.forEach((p) => candles.removePriceLine(p));
    priceLines.current = (levels || []).map((l) => candles.createPriceLine({ price: l.price, color: l.color, lineWidth: 1,
      lineStyle: LineStyle.Dashed, axisLabelVisible: true, title: l.title }));
  }, [levels, data]);

  return <div ref={ref} className="w-full" />;
}

export function EquityChart({ points, height = 220 }: { points: { time: number; value: number }[]; height?: number }) {
  const { ref, chart } = useChart(height);
  const series = useRef<ISeriesApi<"Area"> | null>(null);
  useEffect(() => {
    const c = chart.current;
    if (!c) return;
    c.applyOptions({ timeScale: { ...base.timeScale, secondsVisible: false }, handleScroll: false, handleScale: false });
    series.current = c.addAreaSeries({ lineColor: "#EDB450", lineWidth: 2, topColor: "rgba(237,180,80,.22)",
      bottomColor: "rgba(237,180,80,0)", priceLineVisible: false,
      priceFormat: { type: "price", precision: 2, minMove: 0.01 } });
    return () => { series.current = null; };
  }, [chart]);
  useEffect(() => {
    if (!series.current) return;
    const seen = new Set<number>();
    const data = points.filter((p) => !seen.has(p.time) && seen.add(p.time)).sort((a, b) => a.time - b.time)
      .map((p) => ({ time: p.time as UTCTimestamp, value: p.value }));
    series.current.setData(data);
    chart.current?.timeScale().fitContent();
  }, [points, chart]);
  return <div ref={ref} className="w-full" />;
}
