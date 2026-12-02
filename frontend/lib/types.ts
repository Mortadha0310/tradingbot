export type Side = "BUY" | "SELL";
export type BotStatus = "STOPPED" | "RUNNING" | "PAUSED";
export type OperatingMode = "MANUAL" | "SEMI_AUTO" | "FULL_AUTO";
export type AccountMode = "DEMO" | "LIVE";

export interface Account {
  login: number; balance: number; equity: number; margin: number; free_margin: number; margin_level: number;
  currency: string; leverage: number; is_demo: boolean; server: string; company: string; trade_allowed: boolean;
}

export interface Risk {
  day: string; day_start_balance: number; day_start_equity: number; peak_equity: number; trades_today: number;
  wins_today: number; losses_today: number; realized_today: number; consecutive_losses: number; suspended: boolean;
  suspend_kind: string; suspend_reason: string; daily_pnl: number; drawdown_pct: number; daily_loss_limit: number;
}

export interface TradeStats {
  total_trades: number; winning_trades: number; losing_trades: number; win_rate: number; gross_profit: number;
  gross_loss: number; net_profit: number; profit_factor: number | null; commissions: number; avg_win: number;
  avg_loss: number;
}

export interface PositionView {
  ticket: number; symbol: string; side: Side; volume: number; entry_price: number; current_price: number;
  sl: number; tp: number; profit: number; swap: number; commission: number; net_profit: number; open_time: number;
  duration_s: number; strategy: string; confidence: number; client_order_id: string | null; status: string;
  quick_target: number | null;
}

export interface Vote { direction: "BUY" | "SELL" | "NONE"; strength: number; reason: string }

export interface SignalT {
  id: string; symbol: string; timeframe: string; direction: Side; confidence: number; bar_time: number; price: number;
  strategies: string[]; votes: Record<string, Vote>; reasons: string[]; regime: string; context: Record<string, unknown>;
  created_at: number;
}

export interface MarketContext {
  symbol: string; timeframe: string; price: number; trend: "UP" | "DOWN" | "RANGE"; trend_strength: number;
  volatility: string; atr: number; atr_points: number; atr_percentile: number; rsi: number; roc: number;
  momentum: string; spread_points: number; spread_atr_ratio: number; liquidity: string; volume_ratio: number;
  sessions: string[]; supports: number[]; resistances: number[]; structure: string; reversal_risk: string;
  news_risk: boolean; news_reason: string; regime: string; market_open: boolean; quality_score: number;
  blockers: string[]; tradable: boolean;
}

export interface SymbolAnalysis {
  symbol: string; timeframe?: string; bid?: number; ask?: number; spread_points?: number; digits?: number;
  error?: string; context?: MarketContext; indicators?: Record<string, number | null>;
  evaluation?: { signal: SignalT | null; direction: string; confidence: number; votes: Record<string, Vote>;
                 active_strategies: string[]; rejected_reason: string };
}

export interface Pending { signal: SignalT; plan: Record<string, unknown> & { volume: number; sl: number; tp: number;
  risk_amount: number; reward_risk: number }; created: number; expires: number }

export interface Snapshot {
  ts: number; status: BotStatus; operating_mode: OperatingMode; account_mode: AccountMode; broker: string;
  connected: boolean; live_allowed: boolean; account: Account | null; risk: Risk; today: TradeStats;
  positions: PositionView[]; analysis: Record<string, SymbolAnalysis>; pending: Pending[];
  engine: { cycles: number; last_cycle_ms: number; last_error: string; started_at: number | null; symbols: string[];
            timeframe: string };
  warnings: string[];
  diagnostics: Record<string, Diagnostic>;
}

export interface Diagnostic {
  bars: number; traded: number; last: string;
  reasons: { reason: string; count: number; pct: number }[];
}

export interface Trade {
  id: number; client_order_id: string; ticket: number | null; symbol: string; side: Side; volume: number;
  entry_price: number | null; exit_price: number | null; sl: number; tp: number; open_time: string | null;
  close_time: string | null; profit: number; commission: number; swap: number; net_profit: number; strategy: string;
  confidence: number; close_reason: string | null; status: string; account_mode: string; execution_ms: number;
  duration_s: number | null; meta: Record<string, unknown>;
}

export interface LogEntry { id: number; ts: string; level: string; category: string; message: string; data: Record<string, unknown> }

export interface StrategyInfo { name: string; label: string; description: string; regimes: string[] }

export type Unit = "POINTS" | "PIPS" | "CURRENCY" | "BALANCE_PERCENT" | "ATR";

export interface BotSettings {
  operating_mode: OperatingMode; account_mode: AccountMode;
  trading: { symbols: string[]; timeframe: string; lot_size: number; auto_lot: boolean; risk_per_trade_pct: number;
    max_lot: number; max_positions: number; max_positions_per_symbol: number; max_trades_per_day: number;
    loop_interval_ms: number; analysis_bars: number; allow_reentry_same_bar: boolean; cooldown_after_close_s: number;
    deviation_points: number; approval_timeout_s: number };
  exits: { tp_enabled: boolean; tp_value: number; tp_unit: Unit; sl_value: number; sl_unit: Unit;
    quick_profit_enabled: boolean; quick_profit_min_net: number; quick_profit_buffer: number;
    include_exit_commission: boolean; breakeven_enabled: boolean; breakeven_trigger_points: number;
    breakeven_offset_points: number; trailing_enabled: boolean; trailing_start_points: number;
    trailing_distance_points: number; trailing_step_points: number; time_exit_enabled: boolean;
    max_trade_duration_min: number };
  strategy: { mode: "SINGLE" | "COMBINED" | "CONFIRMATION" | "AUTO"; single_strategy: string; enabled: string[];
    weights: Record<string, number>; min_confirmations: number; min_confidence: number;
    params: Record<string, Record<string, number>> };
  risk: { max_daily_loss: number; max_daily_loss_pct: number; max_drawdown_pct: number; max_risk_per_trade_pct: number;
    max_consecutive_losses: number; max_spread_points: number; spread_overrides: Record<string, number>;
    max_spread_atr_ratio: number; min_margin_level_pct: number; min_reward_risk: number };
  filters: { allowed_sessions: string[]; news_blackouts: { start: string; end: string; label: string; symbols: string[] }[];
    news_volatility_filter: boolean; abnormal_range_atr: number; avoid_low_liquidity: boolean };
}

export interface BacktestMetrics {
  total_trades: number; winning_trades: number; losing_trades: number; win_rate: number; gross_profit: number;
  gross_loss: number; net_profit: number; return_pct: number; profit_factor: number | null; avg_win: number;
  avg_loss: number; largest_win: number; largest_loss: number; expectancy: number; total_commissions: number;
  max_drawdown: number; max_drawdown_pct: number; max_consecutive_losses: number; max_consecutive_wins: number;
  avg_duration_s: number; sharpe_per_trade: number; exit_reasons: Record<string, number>; final_balance: number;
  bars: number; start: number; end: number;
}
