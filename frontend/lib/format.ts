export const money = (v: number | null | undefined, ccy = "USD", signed = false) => {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const s = new Intl.NumberFormat("en-US", { style: "currency", currency: ccy || "USD", minimumFractionDigits: 2,
    maximumFractionDigits: 2 }).format(Math.abs(v));
  if (signed) return (v > 0 ? "+" : v < 0 ? "−" : "") + s;
  return v < 0 ? "−" + s : s;
};

export const num = (v: number | null | undefined, digits = 2) =>
  v === null || v === undefined || Number.isNaN(v) ? "—" : v.toFixed(digits);

export const pct = (v: number | null | undefined, digits = 1) =>
  v === null || v === undefined || Number.isNaN(v) ? "—" : `${v.toFixed(digits)}%`;

export const price = (v: number | null | undefined, digits = 5) =>
  v === null || v === undefined || v === 0 ? "—" : v.toFixed(digits);

export const duration = (s: number | null | undefined) => {
  if (s === null || s === undefined) return "—";
  s = Math.max(0, Math.round(s));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
  return `${Math.floor(s / 3600)}h ${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}m`;
};

export const time = (iso: string | number | null | undefined, withDate = false) => {
  if (!iso) return "—";
  const d = typeof iso === "number" ? new Date(iso * 1000) : new Date(iso);
  const t = d.toLocaleTimeString("en-GB", { hour12: false });
  return withDate ? `${d.toLocaleDateString("en-GB", { day: "2-digit", month: "short" })} ${t}` : t;
};

export const tone = (v: number | null | undefined) =>
  v === null || v === undefined || v === 0 ? "text-fog-300" : v > 0 ? "text-long-400" : "text-short-400";

export const digitsFor = (symbol: string) =>
  /JPY/.test(symbol) ? 3 : /XAU|XAG|BTC|ETH|US30|NAS|SPX/.test(symbol) ? 2 : 5;

export const cx = (...c: (string | false | null | undefined)[]) => c.filter(Boolean).join(" ");
