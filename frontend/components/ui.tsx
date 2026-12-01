"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { cx } from "@/lib/format";

export function Panel({ title, right, children, className, bodyClass }: {
  title?: ReactNode; right?: ReactNode; children: ReactNode; className?: string; bodyClass?: string;
}) {
  return (
    <section className={cx("rounded-[10px] border border-ink-700/80 bg-ink-850 animate-rise", className)}>
      {(title || right) && (
        <header className="flex items-center justify-between gap-3 border-b border-ink-700/70 px-4 py-2.5">
          <h2 className="label !text-fog-400">{title}</h2>
          <div className="flex items-center gap-2">{right}</div>
        </header>
      )}
      <div className={cx("p-4", bodyClass)}>{children}</div>
    </section>
  );
}

export function Stat({ label, value, sub, valueClass, accent }: {
  label: string; value: ReactNode; sub?: ReactNode; valueClass?: string; accent?: "long" | "short" | "brass";
}) {
  return (
    <div className="relative overflow-hidden rounded-[10px] border border-ink-700/80 bg-ink-850 px-4 py-3.5">
      {accent && (
        <span className={cx("absolute inset-y-0 left-0 w-[2px]",
          accent === "long" ? "bg-long-400" : accent === "short" ? "bg-short-400" : "bg-brass-400")} />
      )}
      <div className="label">{label}</div>
      <div className={cx("num mt-1.5 text-[22px] font-medium leading-none text-fog-100", valueClass)}>{value}</div>
      {sub && <div className="mt-2 text-xs text-fog-500">{sub}</div>}
    </div>
  );
}

const badgeTones = {
  neutral: "border-ink-600 text-fog-300 bg-ink-800",
  long: "border-long-500/40 text-long-300 bg-long-900/60",
  short: "border-short-500/40 text-short-300 bg-short-900/60",
  brass: "border-brass-500/40 text-brass-300 bg-brass-900/60",
  info: "border-signal-400/30 text-signal-400 bg-signal-900/60",
};

export function Badge({ tone = "neutral", children, className }: {
  tone?: keyof typeof badgeTones; children: ReactNode; className?: string;
}) {
  return (
    <span className={cx("inline-flex items-center gap-1 rounded-[5px] border px-1.5 py-[1px] text-2xs font-medium uppercase tracking-wider",
      badgeTones[tone], className)}>{children}</span>
  );
}

export function SideTag({ side }: { side: "BUY" | "SELL" | string }) {
  const buy = side === "BUY";
  return (
    <span className={cx("inline-flex w-[42px] items-center justify-center rounded-[4px] py-[2px] text-2xs font-semibold tracking-wider",
      buy ? "bg-long-400/15 text-long-300" : "bg-short-400/15 text-short-300")}>
      {buy ? "▲ BUY" : "▼ SELL"}
    </span>
  );
}

const btnTones = {
  default: "border-ink-600 bg-ink-800 text-fog-100 hover:border-fog-600 hover:bg-ink-750",
  primary: "border-brass-400 bg-brass-400 text-ink-950 hover:bg-brass-300 font-semibold",
  long: "border-long-500/60 bg-long-900 text-long-300 hover:bg-long-500/20",
  short: "border-short-500/60 bg-short-900 text-short-300 hover:bg-short-500/20",
  danger: "border-short-500 bg-short-500 text-white hover:bg-short-400 font-semibold",
  ghost: "border-transparent bg-transparent text-fog-400 hover:text-fog-100 hover:bg-ink-800",
};

export function Button({ tone = "default", size = "md", className, children, ...rest }: {
  tone?: keyof typeof btnTones; size?: "sm" | "md";
} & React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button {...rest}
      className={cx("inline-flex items-center justify-center gap-1.5 rounded-[7px] border transition-colors disabled:cursor-not-allowed disabled:opacity-40",
        size === "sm" ? "h-7 px-2.5 text-xs" : "h-9 px-3.5 text-[13px]", btnTones[tone], className)}>
      {children}
    </button>
  );
}

export function Segmented<T extends string>({ value, options, onChange, size = "md" }: {
  value: T; options: { value: T; label: string }[]; onChange: (v: T) => void; size?: "sm" | "md";
}) {
  return (
    <div className="inline-flex rounded-[8px] border border-ink-700 bg-ink-900 p-[3px]">
      {options.map((o) => (
        <button key={o.value} type="button" onClick={() => onChange(o.value)}
          className={cx("rounded-[6px] font-medium transition-colors",
            size === "sm" ? "px-2 py-1 text-2xs tracking-wider" : "px-3 py-1.5 text-xs tracking-wide",
            value === o.value ? "bg-ink-700 text-fog-100 shadow-[inset_0_0_0_1px_rgba(255,255,255,.06)]" : "text-fog-500 hover:text-fog-300")}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function Toggle({ checked, onChange, label, hint }: {
  checked: boolean; onChange: (v: boolean) => void; label?: ReactNode; hint?: ReactNode;
}) {
  return (
    <label className="flex cursor-pointer items-start justify-between gap-4 py-1.5">
      <span>
        <span className="text-[13px] text-fog-100">{label}</span>
        {hint && <span className="mt-0.5 block text-xs text-fog-500">{hint}</span>}
      </span>
      <button type="button" role="switch" aria-checked={checked} onClick={() => onChange(!checked)}
        className={cx("relative mt-0.5 h-[18px] w-8 shrink-0 rounded-full border transition-colors",
          checked ? "border-brass-400 bg-brass-400/90" : "border-ink-600 bg-ink-800")}>
        <span className={cx("absolute top-[2px] h-3 w-3 rounded-full transition-all",
          checked ? "left-[15px] bg-ink-950" : "left-[2px] bg-fog-500")} />
      </button>
    </label>
  );
}

export function Field({ label, hint, children, className }: {
  label: ReactNode; hint?: ReactNode; children: ReactNode; className?: string;
}) {
  return (
    <label className={cx("block", className)}>
      <span className="label mb-1.5 block">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-xs text-fog-500">{hint}</span>}
    </label>
  );
}

const inputCls = "h-9 w-full rounded-[7px] border border-ink-700 bg-ink-900 px-2.5 text-[13px] text-fog-100 placeholder:text-fog-600 focus:border-brass-500 focus:outline-none";

export function NumberInput({ value, onChange, step = 0.01, min, max, suffix }: {
  value: number; onChange: (v: number) => void; step?: number; min?: number; max?: number; suffix?: string;
}) {
  const [text, setText] = useState(String(value));
  const focused = useRef(false);
  useEffect(() => { if (!focused.current) setText(String(value)); }, [value]);
  return (
    <div className="relative">
      <input type="number" className={cx(inputCls, "num", suffix && "pr-12")} value={text} step={step} min={min} max={max}
        onFocus={() => (focused.current = true)}
        onBlur={() => { focused.current = false; setText(String(value)); }}
        onChange={(e) => { setText(e.target.value); const n = parseFloat(e.target.value); if (!Number.isNaN(n)) onChange(n); }} />
      {suffix && <span className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-2xs uppercase tracking-wider text-fog-500">{suffix}</span>}
    </div>
  );
}

export function TextInput(props: React.InputHTMLAttributes<HTMLInputElement>) {
  return <input {...props} className={cx(inputCls, props.className)} />;
}

export function Select<T extends string>({ value, onChange, options }: {
  value: T; onChange: (v: T) => void; options: { value: T; label: string }[];
}) {
  return (
    <select className={cx(inputCls, "appearance-none bg-[url('data:image/svg+xml;utf8,<svg xmlns=%22http://www.w3.org/2000/svg%22 width=%2210%22 height=%226%22><path d=%22M0 0l5 6 5-6z%22 fill=%22%23667080%22/></svg>')] bg-[right_10px_center] bg-no-repeat pr-7")}
      value={value} onChange={(e) => onChange(e.target.value as T)}>
      {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
    </select>
  );
}

export function Meter({ value, max = 100, tone = "brass", className }: {
  value: number; max?: number; tone?: "brass" | "long" | "short" | "info"; className?: string;
}) {
  const w = Math.max(0, Math.min(100, (value / (max || 1)) * 100));
  const color = { brass: "bg-brass-400", long: "bg-long-400", short: "bg-short-400", info: "bg-signal-400" }[tone];
  return (
    <div className={cx("h-[5px] w-full overflow-hidden rounded-full bg-ink-700", className)}>
      <div className={cx("h-full rounded-full transition-[width] duration-500", color)} style={{ width: `${w}%` }} />
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="grid-bg flex flex-col items-center justify-center rounded-[8px] border border-dashed border-ink-700 px-6 py-10 text-center">
      <div className="text-[13px] text-fog-300">{title}</div>
      {children && <div className="mt-1 max-w-md text-xs text-fog-500">{children}</div>}
    </div>
  );
}

export function Confirm({ open, title, body, confirmLabel, tone = "danger", requireText, onConfirm, onClose }: {
  open: boolean; title: string; body: ReactNode; confirmLabel: string; tone?: "danger" | "primary";
  requireText?: string; onConfirm: () => void; onClose: () => void;
}) {
  const [text, setText] = useState("");
  useEffect(() => { if (open) setText(""); }, [open]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    if (open) window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);
  if (!open) return null;
  const ok = !requireText || text.trim().toUpperCase() === requireText;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-ink-950/75 p-4 backdrop-blur-[2px]" onClick={onClose}>
      <div className="w-full max-w-md animate-rise rounded-[12px] border border-ink-600 bg-ink-850 p-5 shadow-2xl"
        onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
        <h3 className="text-[15px] font-semibold text-fog-100">{title}</h3>
        <div className="mt-2 text-[13px] leading-relaxed text-fog-400">{body}</div>
        {requireText && (
          <div className="mt-4">
            <div className="label mb-1.5">Type <span className="num text-brass-300">{requireText}</span> to confirm</div>
            <TextInput autoFocus value={text} onChange={(e) => setText(e.target.value)} />
          </div>
        )}
        <div className="mt-5 flex justify-end gap-2">
          <Button tone="ghost" onClick={onClose}>Cancel</Button>
          <Button tone={tone} disabled={!ok} onClick={() => { onConfirm(); onClose(); }}>{confirmLabel}</Button>
        </div>
      </div>
    </div>
  );
}

export function ReasonTag({ reason }: { reason: string | null }) {
  const r = reason || "—";
  const t = r === "QUICK_PROFIT" || r === "TAKE_PROFIT" || r === "TRAILING_STOP" ? "long"
    : r === "STOP_LOSS" || r === "STOP_OUT" || r === "EMERGENCY" ? "short" : "neutral";
  return <Badge tone={t}>{r.replace(/_/g, " ")}</Badge>;
}
