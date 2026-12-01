"use client";

import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { WS_URL, api } from "./api";
import type { LogEntry, Snapshot } from "./types";

type Toast = { id: number; kind: "ok" | "err" | "info"; text: string };

interface LiveState {
  snap: Snapshot | null;
  online: boolean;
  logs: LogEntry[];
  tradeEvents: number;           // increments when a trade opens/closes (refresh triggers)
  toasts: Toast[];
  notify: (kind: Toast["kind"], text: string) => void;
  command: <T = unknown>(path: string, body?: unknown, okText?: string) => Promise<T | null>;
}

const Ctx = createContext<LiveState | null>(null);

export function LiveProvider({ children }: { children: ReactNode }) {
  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [online, setOnline] = useState(false);
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [tradeEvents, setTradeEvents] = useState(0);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const wsRef = useRef<WebSocket | null>(null);
  const retry = useRef(1000);
  const toastId = useRef(0);

  const notify = useCallback((kind: Toast["kind"], text: string) => {
    const id = ++toastId.current;
    setToasts((t) => [...t.slice(-3), { id, kind, text }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), kind === "err" ? 7000 : 3500);
  }, []);

  useEffect(() => {
    let closed = false;
    let pingTimer: ReturnType<typeof setInterval> | undefined;
    api.get<LogEntry[]>("/api/logs?limit=150").then((l) => setLogs(l)).catch(() => undefined);

    const connect = () => {
      if (closed) return;
      const ws = new WebSocket(WS_URL);
      wsRef.current = ws;
      ws.onopen = () => {
        setOnline(true);
        retry.current = 1000;
        pingTimer = setInterval(() => ws.readyState === 1 && ws.send("ping"), 20000);
      };
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.type === "snapshot") setSnap(msg.data);
        else if (msg.type === "log") setLogs((l) => [msg.data, ...l].slice(0, 400));
        else if (msg.type === "trade_opened" || msg.type === "trade_closed") setTradeEvents((n) => n + 1);
        else if (msg.type === "approval_required")
          notify("info", `Approval required: ${msg.data.signal.direction} ${msg.data.signal.symbol}`);
      };
      ws.onclose = () => {
        setOnline(false);
        clearInterval(pingTimer);
        if (!closed) setTimeout(connect, retry.current);
        retry.current = Math.min(retry.current * 2, 15000);
      };
      ws.onerror = () => ws.close();
    };
    connect();
    return () => { closed = true; clearInterval(pingTimer); wsRef.current?.close(); };
  }, [notify]);

  const command = useCallback(async <T,>(path: string, body?: unknown, okText?: string) => {
    try {
      const r = await api.post<T>(path, body);
      if (okText) notify("ok", okText);
      return r;
    } catch (e) {
      notify("err", (e as Error).message);
      return null;
    }
  }, [notify]);

  return <Ctx.Provider value={{ snap, online, logs, tradeEvents, toasts, notify, command }}>{children}</Ctx.Provider>;
}

export function useLive() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useLive outside LiveProvider");
  return v;
}
