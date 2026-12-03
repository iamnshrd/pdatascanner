import type {
  DiscrepancyPairItem,
  EventGroupItem,
  FilterConfig,
  LiveBookQuote,
  MarketItem,
  MonotonicityViolationItem,
  MutedEvent,
  SimilarEventItem,
  StatusResponse,
} from './types';

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
    ...init,
  });
  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`HTTP ${resp.status}: ${text}`);
  }
  return resp.json() as Promise<T>;
}

export const api = {
  getStatus: () => request<StatusResponse>('/api/status'),

  getCleanTape: (params: { search?: string; venue?: string; sort_by?: string }) => {
    const qs = new URLSearchParams();
    if (params.search) qs.set('search', params.search);
    if (params.venue && params.venue !== 'all') qs.set('venue', params.venue);
    if (params.sort_by) qs.set('sort_by', params.sort_by);
    return request<{ total: number; items: EventGroupItem[]; preset: string }>(
      `/api/radar/clean-tape?${qs.toString()}`
    );
  },

  getAwakening: (params: { search?: string; venue?: string }) => {
    const qs = new URLSearchParams();
    if (params.search) qs.set('search', params.search);
    if (params.venue && params.venue !== 'all') qs.set('venue', params.venue);
    return request<{ total: number; items: MarketItem[]; preset: string }>(
      `/api/radar/awakening?${qs.toString()}`
    );
  },

  getFreshListings: (params: { search?: string; venue?: string }) => {
    const qs = new URLSearchParams();
    if (params.search) qs.set('search', params.search);
    if (params.venue && params.venue !== 'all') qs.set('venue', params.venue);
    return request<{ total: number; items: MarketItem[]; preset: string }>(
      `/api/radar/fresh-listings?${qs.toString()}`
    );
  },

  getDiscrepancy: (params: { search?: string; verify_live?: boolean }) => {
    const qs = new URLSearchParams();
    if (params.search) qs.set('search', params.search);
    if (params.verify_live) qs.set('verify_live', 'true');
    return request<{
      pairs_total: number;
      pairs: DiscrepancyPairItem[];
      monotonicity_total: number;
      monotonicity: MonotonicityViolationItem[];
      live_verified: boolean;
    }>(`/api/radar/discrepancy?${qs.toString()}`);
  },

  getSimilarEvents: (source: string, eventId: string) =>
    request<{ source: string; event_id: string; similar: SimilarEventItem[] }>(
      `/api/events/${encodeURIComponent(source)}/${encodeURIComponent(eventId)}/similar`
    ),

  checkLiveBook: (source: 'polymarket' | 'kalshi', marketId: string) =>
    request<LiveBookQuote>('/api/live-book', {
      method: 'POST',
      body: JSON.stringify({ source, market_id: marketId, force_refresh: true }),
    }),

  getSettings: () => request<FilterConfig>('/api/settings'),

  saveSettings: (cfg: FilterConfig) =>
    request<FilterConfig>('/api/settings', {
      method: 'PUT',
      body: JSON.stringify(cfg),
    }),

  applyPreset: (preset: 'strict' | 'balanced' | 'wide') =>
    request<FilterConfig>(`/api/settings/preset/${preset}`, { method: 'POST' }),

  listMuted: () => request<{ total: number; items: MutedEvent[] }>('/api/muted'),

  muteEvent: (source: string, eventId: string, title: string) =>
    request<{ muted: boolean }>('/api/muted', {
      method: 'POST',
      body: JSON.stringify({ source, event_id: eventId, title }),
    }),

  unmuteEvent: (source: string, eventId: string) =>
    request<{ unmuted: boolean }>(
      `/api/muted/${encodeURIComponent(source)}/${encodeURIComponent(eventId)}`,
      { method: 'DELETE' }
    ),

  pollNow: () => request<Record<string, unknown>>('/api/actions/poll-now', { method: 'POST' }),

  testDigest: () =>
    request<{ sent: boolean; reason?: string; preview?: string }>('/api/actions/test-digest', {
      method: 'POST',
    }),
};
