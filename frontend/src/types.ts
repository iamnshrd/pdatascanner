export type PresetName = 'strict' | 'balanced' | 'wide' | 'custom';

export interface FilterConfig {
  preset_name: PresetName;
  venues: string[];
  categories: string[];
  hide_price_derivatives: boolean;
  allowed_quote_tiers: string[];
  prob_min: number;
  prob_max: number;
  max_spread: number;
  min_volume_24hr: number;
  kalshi_min_depth_usd: number;
  polymarket_min_liquidity_usd: number;
  min_hours_to_end: number;
  awakening_min_age_hours: number;
  awakening_min_vol_accel_ratio: number;
  awakening_min_vol_24h_change: number;
  awakening_min_fresh_share: number;
  awakening_min_abs_prob_change: number;
  fresh_max_age_hours: number;
  fresh_min_volume_24hr: number;
  fresh_allowed_quote_tiers: string[];
  fresh_prob_min: number;
  fresh_prob_max: number;
  fresh_max_spread: number;
  discrepancy_min_gap: number;
  monotonicity_min_violation: number;
  tg_awakening_enabled: boolean;
  tg_awakening_min_vol_24hr: number;
  tg_awakening_min_vol_accel_ratio: number;
  tg_awakening_min_abs_prob_change: number;
  tg_cooldown_hours: number;
  tg_digest_enabled: boolean;
  tg_digest_times: string[];
  tg_timezone: string;
  archive_enabled: boolean;
  gdrive_upload_enabled: boolean;
}

export interface LiveBookQuote {
  source: string;
  market_id: string;
  best_bid: number | null;
  best_ask: number | null;
  midpoint: number | null;
  spread: number | null;
  bid_size_usd: number | null;
  ask_size_usd: number | null;
  bid_contracts: number | null;
  ask_contracts: number | null;
  last_trade_price: number | null;
  venue_status: string | null;
  fetched_at: string;
  error: string | null;
}

export interface MarketItem {
  source: string;
  market_id: string;
  event_id: string;
  event_title: string;
  question: string;
  outcome_label: string | null;
  categories: string[];
  countries: string[];
  probability: number | null;
  prob_24h_change: number | null;
  best_bid: number | null;
  best_ask: number | null;
  spread: number | null;
  best_bid_size: number | null;
  best_ask_size: number | null;
  liquidity: number | null;
  depth_metric_label: string;
  depth_metric_usd: number | null;
  quote_tier: string | null;
  price_basis: string | null;
  volume_24hr: number;
  volume_24h_change: number | null;
  volume_total: number;
  open_interest: number | null;
  normalized_vol_24hr: number | null;
  normalized_volume: number | null;
  added_at: string | null;
  end_date: string | null;
  tracked_under_24h: boolean;
  age_hours: number | null;
  hours_to_end: number | null;
  annualized_irr_pct: number | null;
  snapshot_age_min: number | null;
  chart_24h: number[];
  venue_url: string | null;
  pdata_url: string | null;
  vol_accel_ratio: number | null;
  fresh_vol_share: number | null;
  rank_jump: number | null;
  trigger_reasons: string[];
  live_quote: LiveBookQuote | null;
}

export interface EventGroupItem {
  source: string;
  event_id: string;
  title: string;
  categories: string[];
  countries: string[];
  total_volume_24hr: number;
  total_volume_24h_change: number | null;
  total_volume: number;
  open_interest: number | null;
  max_abs_prob_change: number | null;
  lead_market: MarketItem;
  markets: MarketItem[];
  market_count: number;
  pdata_url: string | null;
  venue_url: string | null;
}

export interface DiscrepancyLeg {
  source: string;
  event_id: string;
  market_id: string;
  title: string;
  outcome: string | null;
  probability: number | null;
  best_bid: number | null;
  best_ask: number | null;
  volume_24hr: number;
  volume: number;
  end_date: string | null;
  pdata_url: string | null;
  venue_url: string | null;
  live_quote: LiveBookQuote | null;
}

export interface DiscrepancyPairItem {
  question: string;
  outcome: string | null;
  categories: string[];
  left: DiscrepancyLeg;
  right: DiscrepancyLeg;
  pdata_gap: number;
  live_gap: number | null;
  live_executable_edge: number | null;
  cheaper_venue: string | null;
  end_date_diff_days: number | null;
  end_date_warning: boolean;
  days_to_end: number | null;
  gross_irr_pct: number | null;
  live_irr_pct: number | null;
  similarity: number | null;
}

export interface MonotonicityViolationItem {
  source: string;
  event_id: string;
  event_title: string;
  categories: string[];
  earlier_market: MarketItem;
  later_market: MarketItem;
  earlier_deadline: string;
  later_deadline: string;
  violation_pp: number;
  pdata_url: string | null;
}

export interface VenueStatusInfo {
  source: string;
  checked_at: string | null;
  cycle_period_s: number | null;
  coverage: string | null;
  in_totals: number;
  late: number;
  api_version: string | null;
}

export interface ArchiveStatus {
  archive_enabled: boolean;
  gdrive_upload_enabled: boolean;
  local_retention_days: number;
  db_size_mb: number;
  table_counts: Record<string, number>;
  gdrive_readiness: {
    credentials_present: boolean;
    token_present: boolean;
    folder_id_set: boolean;
    ready: boolean;
  };
  last_archive_run: Record<string, unknown> | null;
  note: string;
}

export interface StatusResponse {
  now_utc: string;
  poll_interval_minutes: number;
  latest_poll: {
    started_at: string;
    finished_at: string | null;
    status: string;
    events_count: number;
    markets_count: number;
    pairs_count: number;
    alerts_sent: number;
    error: string | null;
  } | null;
  venues: Record<string, VenueStatusInfo>;
  counts: {
    events_loaded: number;
    markets_loaded: number;
    pairs_loaded: number;
    muted_events: number;
  };
  telegram: {
    configured: boolean;
    awakening_enabled: boolean;
    digest_enabled: boolean;
    digest_times: string[];
    timezone: string;
  };
  archive: ArchiveStatus;
  all_categories: string[];
  default_categories: string[];
  core_venues: string[];
}

export interface MutedEvent {
  source: string;
  event_id: string;
  title: string;
  reason: string;
  muted_at: string;
}

export interface SimilarEventItem {
  source: string;
  id: string;
  title: string;
  prob: number | null;
  prob_24h_change: number | null;
  volume_24hr: number | null;
  score: number | null;
  is_cross_platform_equiv: boolean;
  market_count: number;
  pdata_url: string | null;
  markets?: Array<{ name: string; prob: number | null; prob_24h_change: number | null }>;
}
