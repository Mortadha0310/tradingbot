"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, type ReactNode } from "react";
import { useLive } from "@/lib/live";
import { cx, money } from "@/lib/format";
import type { OperatingMode } from "@/lib/types";
import { Badge, Button, Confirm, Segmented } from "./ui";

const NAV = [
  { href: "/", label: "Overview", icon: "M3 13h4v8H3zM10 3h4v18h-4zM17 9h4v12h-4z" },
  { href: "/trading", label: "Live Trading", icon: "M3 17l6-6 4 4 8-8M15 7h6v6" },
  { href: "/market", label: "Market Analysis", icon: "M4 19V5M4 19h16M8 15v-4M12 15V8M16 15v-6" },
  { href: "/backtest", label: "Backtesting", icon: "M12 8v4l3 2M3 12a9 9 0 1 0 3-6.7M3 4v4h4" },
  { href: "/history", label: "Trade History", icon: "M4 6h16M4 12h16M4 18h10" },
  { href: "/settings", label: "Configuration", icon: "M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0M16 4v4M10 10v4M18 16v4" },
  { href: "/logs", label: "Activity Log", icon: "M5 4h14v16H5zM9 8h6M9 12h6M9 16h3" },
];

function Icon({ d }: { d: string }) {
  return (
    <svg viewBox="0 0 24 24" className="h-[17px] w-[17px] shrink-0" fill="none" stroke="currentColor" strokeWidth={1.6}
      strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d={d} /></svg>
  );
}

function Sidebar({ open, onClose }: { open: boolean; onClose: () => void }) {
  const path = usePathname();
  const { snap, online } = useLive();
  return (
    <>
      {open && <div className="fixed inset-0 z-30 bg-ink-950/70 lg:hidden" onClick={onClose} />}
      <aside className={cx("fixed inset-y-0 left-0 z-40 flex w-[224px] flex-col border-r border-ink-700/70 bg-ink-900 transition-transform lg:translate-x-0",
        open ? "translate-x-0" : "-translate-x-full")}>
        <div className="flex h-14 items-center gap-2.5 border-b border-ink-700/70 px-4">
          <svg viewBox="0 0 28 28" className="h-7 w-7" aria-hidden>
            <rect x="1" y="1" width="26" height="26" rx="7" fill="#13181E" stroke="#2A3340" />
            <path d="M7 18l4.5-5 3.5 3 6-7" fill="none" stroke="#EDB450" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
            <circle cx="21" cy="9" r="1.8" fill="#3DDC97" />
          </svg>
          <div>
            <div className="text-[14px] font-semibold tracking-tight text-fog-100">ScalpDesk</div>
            <div className="text-2xs uppercase tracking-[0.16em] text-fog-500">MT5 Automation</div>
          </div>
        </div>
        <nav className="flex-1 space-y-0.5 p-2.5">
          {NAV.map((n) => {
            const active = n.href === "/" ? path === "/" : path.startsWith(n.href);
            const badge = n.href === "/trading" ? (snap?.positions.length || 0) + (snap?.pending.length || 0) : 0;
            return (
              <Link key={n.href} href={n.href} onClick={onClose}
                className={cx("group flex items-center gap-3 rounded-[7px] px-3 py-2 text-[13px] transition-colors",
                  active ? "bg-ink-750 text-fog-100" : "text-fog-400 hover:bg-ink-800 hover:text-fog-100")}>
                <span className={active ? "text-brass-400" : "text-fog-500 group-hover:text-fog-300"}><Icon d={n.icon} /></span>
                <span className="flex-1">{n.label}</span>
                {badge > 0 && <span className="num rounded bg-brass-400/15 px-1.5 text-2xs text-brass-300">{badge}</span>}
              </Link>
            );
          })}
        </nav>
        <div className="space-y-2 border-t border-ink-700/70 p-4 text-xs">
          <div className="flex items-center justify-between text-fog-500">
            <span>Dashboard link</span>
            <span className={cx("flex items-center gap-1.5", online ? "text-long-400" : "text-short-400")}>
              <span className={cx("h-1.5 w-1.5 rounded-full", online ? "bg-long-400" : "bg-short-400")} />
              {online ? "live" : "offline"}
            </span>
          </div>
          <div className="flex items-center justify-between text-fog-500">
            <span>Broker</span>
            <span className={snap?.connected ? "text-fog-300" : "text-short-400"}>
              {snap ? `${snap.broker.toUpperCase()} · ${snap.connected ? "connected" : "down"}` : "—"}
            </span>
          </div>
          <div className="flex items-center justify-between text-fog-500">
            <span>Cycle</span>
            <span className="num text-fog-300">{snap ? `${snap.engine.last_cycle_ms.toFixed(0)} ms` : "—"}</span>
          </div>
          <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer" className="block pt-1 text-2xs text-fog-600 hover:text-fog-400">
            Charts by TradingView Lightweight Charts™</a>
        </div>
      </aside>
    </>
  );
}

const MODES: { value: OperatingMode; label: string }[] = [
  { value: "MANUAL", label: "MANUAL" }, { value: "SEMI_AUTO", label: "SEMI" }, { value: "FULL_AUTO", label: "FULL AUTO" },
];

function TopBar({ onMenu }: { onMenu: () => void }) {
  const { snap, command } = useLive();
  const [confirm, setConfirm] = useState<null | "close" | "emergency">(null);
  const status = snap?.status ?? "STOPPED";
  const statusTone = status === "RUNNING" ? "text-long-400" : status === "PAUSED" ? "text-brass-400" : "text-fog-500";
  const dotTone = status === "RUNNING" ? "bg-long-400 animate-pulseDot" : status === "PAUSED" ? "bg-brass-400" : "bg-fog-600";
  const acc = snap?.account;
  const live = snap?.account_mode === "LIVE";
  return (
    <header className="sticky top-0 z-20 border-b border-ink-700/70 bg-ink-950/90 backdrop-blur">
      <div className="flex min-h-14 flex-wrap items-center gap-x-4 gap-y-2 px-4 py-2 lg:px-6">
        <button className="text-fog-400 lg:hidden" onClick={onMenu} aria-label="Open menu">
          <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={1.8}><path d="M4 7h16M4 12h16M4 17h16" /></svg>
        </button>
        <div className="flex items-center gap-2.5">
          <span className={cx("h-2 w-2 rounded-full", dotTone)} />
          <span className={cx("text-[13px] font-semibold tracking-wide", statusTone)}>{status}</span>
          {snap?.risk.suspended && <Badge tone="short">Suspended</Badge>}
          <Badge tone={live ? "short" : "info"}>{live ? "LIVE · real money" : "DEMO"}</Badge>
        </div>

        <div className="hidden items-center gap-5 border-l border-ink-700 pl-4 md:flex">
          <div><div className="label">Equity</div><div className="num text-[13px] text-fog-100">{money(acc?.equity, acc?.currency)}</div></div>
          <div><div className="label">Today</div>
            <div className={cx("num text-[13px]", (snap?.risk.daily_pnl ?? 0) >= 0 ? "text-long-400" : "text-short-400")}>
              {money(snap?.risk.daily_pnl, acc?.currency, true)}</div></div>
          <div><div className="label">Open</div><div className="num text-[13px] text-fog-100">{snap?.positions.length ?? 0}</div></div>
        </div>

        <div className="ml-auto flex flex-wrap items-center gap-2">
          <Segmented value={snap?.operating_mode ?? "FULL_AUTO"} options={MODES} size="sm"
            onChange={(m) => command("/api/bot/mode", { mode: m }, `Mode: ${m.replace("_", " ")}`)} />
          {status !== "RUNNING" ? (
            <Button tone="long" onClick={() => command("/api/bot/start", undefined, "Bot started")}>
              <svg viewBox="0 0 12 12" className="h-3 w-3" fill="currentColor"><path d="M2 1l9 5-9 5z" /></svg>Start
            </Button>
          ) : (
            <Button onClick={() => command("/api/bot/pause", undefined, "Bot paused")}>
              <svg viewBox="0 0 12 12" className="h-3 w-3" fill="currentColor"><path d="M2 1h3v10H2zM7 1h3v10H7z" /></svg>Pause
            </Button>
          )}
          <Button disabled={status === "STOPPED"} onClick={() => command("/api/bot/stop", undefined, "Bot stopped - no new trades")}>
            <svg viewBox="0 0 12 12" className="h-3 w-3" fill="currentColor"><rect x="2" y="2" width="8" height="8" rx="1" /></svg>Stop
          </Button>
          <Button tone="short" onClick={() => setConfirm("close")} disabled={!snap?.positions.length}>Close all</Button>
          <Button tone="danger" onClick={() => setConfirm("emergency")} title="Stop the bot and close every position">
            Emergency
          </Button>
        </div>
      </div>
      <Confirm open={confirm === "close"} title="Close all bot positions?" confirmLabel="Close all positions"
        body={<>Market orders will be sent to close every position opened by the bot ({snap?.positions.length ?? 0} open). The bot keeps its current status.</>}
        onConfirm={() => command("/api/bot/close-all", undefined, "Close-all sent")} onClose={() => setConfirm(null)} />
      <Confirm open={confirm === "emergency"} title="Emergency stop" confirmLabel="Stop & close everything" requireText="STOP"
        body={<>The bot is <b className="text-fog-100">stopped</b> (no new trades) and <b className="text-fog-100">all bot positions are closed</b> at market immediately.</>}
        onConfirm={() => command("/api/bot/emergency-stop", undefined, "Emergency stop executed")} onClose={() => setConfirm(null)} />
    </header>
  );
}

function Toasts() {
  const { toasts } = useLive();
  return (
    <div className="pointer-events-none fixed bottom-4 right-4 z-50 flex w-[340px] max-w-[calc(100vw-2rem)] flex-col gap-2">
      {toasts.map((t) => (
        <div key={t.id} className={cx("animate-rise whitespace-pre-line rounded-[8px] border px-3.5 py-2.5 text-[13px] shadow-xl",
          t.kind === "err" ? "border-short-500/50 bg-short-900 text-short-300"
            : t.kind === "ok" ? "border-long-500/40 bg-ink-800 text-fog-100" : "border-brass-500/40 bg-ink-800 text-brass-300")}>
          {t.text}
        </div>
      ))}
    </div>
  );
}

function Banner() {
  const { snap, online } = useLive();
  if (!online) return (
    <div className="border-b border-short-500/30 bg-short-900/70 px-6 py-2 text-xs text-short-300">
      Dashboard is not connected to the bot API. Start the backend (<span className="num">python -m app</span>) — reconnecting automatically.
    </div>
  );
  if (snap && !snap.connected) return (
    <div className="border-b border-short-500/30 bg-short-900/70 px-6 py-2 text-xs text-short-300">
      Broker connection lost — trading halted, reconnecting. {snap.engine.last_error}
    </div>
  );
  if (snap?.risk.suspended) return (
    <div className="border-b border-brass-500/30 bg-brass-900/70 px-6 py-2 text-xs text-brass-300">
      New trades suspended by risk management: {snap.risk.suspend_reason}. Review, then reset in Configuration → Risk.
    </div>
  );
  return null;
}

export function Shell({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="min-h-screen">
      <Sidebar open={open} onClose={() => setOpen(false)} />
      <div className="lg:pl-[224px]">
        <TopBar onMenu={() => setOpen(true)} />
        <Banner />
        <main className="mx-auto max-w-[1600px] px-4 py-5 lg:px-6">{children}</main>
      </div>
      <Toasts />
    </div>
  );
}
