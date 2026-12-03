import { Fragment, useCallback, useEffect, useState } from 'react';
import { api } from './api';
import { LiveQuoteStrip } from './components/LiveQuoteStrip';
import { SettingsView } from './components/SettingsView';
import { SimilarDrawer } from './components/SimilarDrawer';
import { Sparkline } from './components/Sparkline';
import {
  fmtAge,
  fmtCents,
  fmtDeltaPp,
  fmtEndDate,
  fmtIrr,
  fmtPct,
  fmtTimeAgo,
  fmtUsd,
} from './format';
import type {
  DiscrepancyPairItem,
  EventGroupItem,
  FilterConfig,
  LiveBookQuote,
  MarketItem,
  MonotonicityViolationItem,
  MutedEvent,
  StatusResponse,
} from './types';

type TabKey = 'clean' | 'awakening' | 'fresh' | 'discrepancy' | 'settings';

function VenueBadge({ source }: { source: string }) {
  return (
    <span className={source === 'polymarket' ? 'badge badge-poly' : 'badge badge-kalshi'}>
      {source === 'polymarket' ? 'POLY' : 'KALSHI'}
    </span>
  );
}

function DeltaText({ value, format }: { value: number | null | undefined; format: 'pp' | 'usd' }) {
  if (value === null || value === undefined) return <span className="delta-muted">—</span>;
  const cls = value > 0 ? 'delta-pos' : value < 0 ? 'delta-neg' : 'delta-muted';
  if (format === 'pp') return <span className={cls}>{fmtDeltaPp(value)}</span>;
  return <span className={cls}>{value > 0 ? `+${fmtUsd(value)}` : fmtUsd(value)}</span>;
}

export default function App() {
  const [tab, setTab] = useState<TabKey>('clean');
  const [theme, setTheme] = useState<'paper' | 'dark'>('paper');
  const [search, setSearch] = useState('');
  const [venue, setVenue] = useState<'all' | 'polymarket' | 'kalshi'>('all');
  const [sortBy, setSortBy] = useState<'volume_24hr' | 'volume_change' | 'prob_change' | 'irr'>('volume_24hr');

  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [config, setConfig] = useState<FilterConfig | null>(null);
  const [cleanTape, setCleanTape] = useState<EventGroupItem[]>([]);
  const [awakening, setAwakening] = useState<MarketItem[]>([]);
  const [freshListings, setFreshListings] = useState<MarketItem[]>([]);
  const [pairs, setPairs] = useState<DiscrepancyPairItem[]>([]);
  const [monotonicity, setMonotonicity] = useState<MonotonicityViolationItem[]>([]);
  const [muted, setMuted] = useState<MutedEvent[]>([]);

  const [expandedEvents, setExpandedEvents] = useState<Record<string, boolean>>({});
  const [liveQuotes, setLiveQuotes] = useState<Record<string, LiveBookQuote>>({});
  const [loadingLiveKey, setLoadingLiveKey] = useState<Record<string, boolean>>({});
  const [verifyingPairs, setVerifyingPairs] = useState(false);
  const [polling, setPolling] = useState(false);
  const [loading, setLoading] = useState(true);
  const [similarTarget, setSimilarTarget] = useState<{ source: string; eventId: string; title: string } | null>(null);
  const [toast, setToast] = useState<string | null>(null);

  const notify = useCallback((msg: string) => {
    setToast(msg);
  }, []);

  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(null), 3200);
    return () => window.clearTimeout(t);
  }, [toast]);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme === 'dark' ? 'dark' : 'paper');
  }, [theme]);

  const loadAll = useCallback(async () => {
    try {
      const [st, cfg, ct, aw, fr, disc, mu] = await Promise.all([
        api.getStatus(),
        api.getSettings(),
        api.getCleanTape({ search, venue, sort_by: sortBy }),
        api.getAwakening({ search, venue }),
        api.getFreshListings({ search, venue }),
        api.getDiscrepancy({ search, verify_live: false }),
        api.listMuted(),
      ]);
      setStatus(st);
      setConfig(cfg);
      setCleanTape(ct.items);
      setAwakening(aw.items);
      setFreshListings(fr.items);
      setPairs(disc.pairs);
      setMonotonicity(disc.monotonicity);
      setMuted(mu.items);
    } catch (err) {
      notify(`Ошибка загрузки данных: ${String(err)}`);
    } finally {
      setLoading(false);
    }
  }, [search, venue, sortBy, notify]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadAll();
    }, 120);
    return () => window.clearTimeout(timer);
  }, [loadAll]);

  // Auto-refresh UI every 60s to reflect background 3–5 min backend polling
  useEffect(() => {
    const id = window.setInterval(() => {
      void loadAll();
    }, 60_000);
    return () => window.clearInterval(id);
  }, [loadAll]);

  const handlePollNow = async () => {
    setPolling(true);
    try {
      const res = await api.pollNow();
      await loadAll();
      notify(`Обновлено: ${String(res.markets_count ?? 0)} рынков, ${String(res.pairs_count ?? 0)} пар`);
    } catch (err) {
      notify(`Ошибка поллинга: ${String(err)}`);
    } finally {
      setPolling(false);
    }
  };

  const handlePreset = async (preset: 'strict' | 'balanced' | 'wide') => {
    try {
      const next = await api.applyPreset(preset);
      setConfig(next);
      await loadAll();
      notify(`Применён пресет «${preset}»`);
    } catch (err) {
      notify(`Ошибка пресета: ${String(err)}`);
    }
  };

  const handleToggleCategory = async (cat: string) => {
    if (!config) return;
    const exists = config.categories.includes(cat);
    const nextCats = exists ? config.categories.filter((c) => c !== cat) : [...config.categories, cat];
    if (nextCats.length === 0) {
      notify('Должна остаться хотя бы одна категория');
      return;
    }
    try {
      const next = await api.saveSettings({ ...config, categories: nextCats });
      setConfig(next);
      await loadAll();
    } catch (err) {
      notify(`Ошибка сохранения категорий: ${String(err)}`);
    }
  };

  const handleCheckLiveBook = async (source: string, marketId: string) => {
    if (source !== 'polymarket' && source !== 'kalshi') return;
    const key = `${source}:${marketId}`;
    setLoadingLiveKey((prev) => ({ ...prev, [key]: true }));
    try {
      const quote = await api.checkLiveBook(source, marketId);
      setLiveQuotes((prev) => ({ ...prev, [key]: quote }));
    } catch (err) {
      notify(`Ошибка живого стакана: ${String(err)}`);
    } finally {
      setLoadingLiveKey((prev) => ({ ...prev, [key]: false }));
    }
  };

  const handleVerifyAllPairs = async () => {
    setVerifyingPairs(true);
    try {
      const res = await api.getDiscrepancy({ search, verify_live: true });
      setPairs(res.pairs);
      setMonotonicity(res.monotonicity);
      notify('Живые стаканы Polymarket и Kalshi перепроверены');
    } catch (err) {
      notify(`Ошибка проверки пар: ${String(err)}`);
    } finally {
      setVerifyingPairs(false);
    }
  };

  const handleMute = async (source: string, eventId: string, title: string) => {
    try {
      await api.muteEvent(source, eventId, title);
      await loadAll();
      notify(`Скрыто событие «${title.slice(0, 42)}»`);
    } catch (err) {
      notify(`Ошибка скрытия: ${String(err)}`);
    }
  };

  const handleUnmute = async (source: string, eventId: string) => {
    try {
      await api.unmuteEvent(source, eventId);
      await loadAll();
      notify('Событие возвращено в ленту');
    } catch (err) {
      notify(`Ошибка возврата: ${String(err)}`);
    }
  };

  const toggleExpand = (key: string) => {
    setExpandedEvents((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const polyStatus = status?.venues?.polymarket;
  const kalshiStatus = status?.venues?.kalshi;

  return (
    <div className="app-shell">
      {/* Header */}
      <header className="topbar">
        <div className="brand-group">
          <h1 className="brand-title">
            <span className="brand-mark">PD</span>
            pdatascanner
          </h1>
          <span className="brand-subtitle">Polymarket · Kalshi Radar</span>
        </div>

        <div className="topbar-meta">
          <span className="status-chip" title="Частота цикла переписи Polymarket на pdata.world">
            <span className={`status-dot ${polyStatus?.late ? 'warn' : ''}`} />
            Polymarket ~{polyStatus?.cycle_period_s ? Math.round(polyStatus.cycle_period_s / 60) : '?'}м
          </span>
          <span className="status-chip" title="Частота цикла переписи Kalshi на pdata.world">
            <span className={`status-dot ${kalshiStatus?.late ? 'warn' : ''}`} />
            Kalshi ~{kalshiStatus?.cycle_period_s ? Math.round(kalshiStatus.cycle_period_s / 60) : '?'}м
          </span>
          <span className="status-chip">
            <span className={`status-dot ${status?.archive.archive_enabled ? '' : 'muted'}`} />
            Архив: {status?.archive.archive_enabled ? 'ON' : 'OFF (ready)'}
          </span>
          <span className="status-chip">
            Синк: {fmtTimeAgo(status?.latest_poll?.finished_at)}
          </span>
          <button
            id="btn-poll-now"
            className="btn btn-primary"
            onClick={handlePollNow}
            disabled={polling}
          >
            {polling ? 'Обновление…' : 'Обновить pdata'}
          </button>
          <button
            id="btn-theme-toggle"
            className="btn"
            onClick={() => setTheme((t) => (t === 'paper' ? 'dark' : 'paper'))}
          >
            {theme === 'paper' ? 'Тёмная тема' : 'Светлая тема'}
          </button>
        </div>
      </header>

      {/* Main Navigation Tabs */}
      <nav className="nav-bar" aria-label="Разделы радара">
        <div className="nav-tabs">
          <button
            id="tab-clean"
            className={`nav-tab ${tab === 'clean' ? 'active' : ''}`}
            onClick={() => setTab('clean')}
          >
            Clean Tape <span className="tab-count">{cleanTape.length}</span>
          </button>
          <button
            id="tab-awakening"
            className={`nav-tab ${tab === 'awakening' ? 'active' : ''}`}
            onClick={() => setTab('awakening')}
          >
            Awakening <span className="tab-count">{awakening.length}</span>
          </button>
          <button
            id="tab-fresh"
            className={`nav-tab ${tab === 'fresh' ? 'active' : ''}`}
            onClick={() => setTab('fresh')}
          >
            Fresh Listings <span className="tab-count">{freshListings.length}</span>
          </button>
          <button
            id="tab-discrepancy"
            className={`nav-tab ${tab === 'discrepancy' ? 'active' : ''}`}
            onClick={() => setTab('discrepancy')}
          >
            Discrepancy &amp; Routing{' '}
            <span className="tab-count">{pairs.length + monotonicity.length}</span>
          </button>
          <button
            id="tab-settings"
            className={`nav-tab ${tab === 'settings' ? 'active' : ''}`}
            onClick={() => setTab('settings')}
          >
            Настройки и архив
          </button>
        </div>
      </nav>

      {/* Content */}
      <main className="main-content">
        {/* Global Controls & Category Strip (shown on all 4 radar tabs) */}
        {tab !== 'settings' && config && (
          <section className="controls-panel" aria-label="Фильтры радара">
            <div className="controls-row">
              <div className="controls-left">
                <input
                  id="input-search"
                  className="search-input"
                  type="search"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Поиск по событиям и исходам…"
                />
                {tab !== 'discrepancy' && (
                  <div className="segmented" role="group" aria-label="Площадка">
                    {(['all', 'polymarket', 'kalshi'] as const).map((v) => (
                      <button
                        key={v}
                        className={venue === v ? 'active' : ''}
                        onClick={() => setVenue(v)}
                      >
                        {v === 'all' ? 'Все (2)' : v === 'polymarket' ? 'Polymarket' : 'Kalshi'}
                      </button>
                    ))}
                  </div>
                )}
                {tab === 'clean' && (
                  <select
                    aria-label="Сортировка Clean Tape"
                    className="btn"
                    value={sortBy}
                    onChange={(e) => setSortBy(e.target.value as typeof sortBy)}
                  >
                    <option value="volume_24hr">Сорт: Объём 24ч</option>
                    <option value="volume_change">Сорт: Прирост Δvol 24ч</option>
                    <option value="prob_change">Сорт: Сдвиг |Δprob|</option>
                    <option value="irr">Сорт: Годовой IRR</option>
                  </select>
                )}
              </div>

              <div className="controls-right">
                <span className="category-label">Пресет:</span>
                <div className="segmented" role="group" aria-label="Пресет фильтров">
                  {(['strict', 'balanced', 'wide'] as const).map((p) => (
                    <button
                      key={p}
                      className={config.preset_name === p ? 'active' : ''}
                      onClick={() => handlePreset(p)}
                    >
                      {p === 'strict' ? 'Strict' : p === 'balanced' ? 'Balanced' : 'Wide'}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <div className="category-strip">
              <span className="category-label">Категории ({config.categories.length}):</span>
              {(status?.all_categories || []).map((cat) => {
                const active = config.categories.includes(cat);
                return (
                  <button
                    key={cat}
                    className={`cat-chip ${active ? 'active' : ''}`}
                    onClick={() => handleToggleCategory(cat)}
                  >
                    {cat}
                  </button>
                );
              })}
            </div>
          </section>
        )}

        {loading && (
          <div className="table-card">
            <div className="empty-state">Загрузка данных из локальной базы pdatascanner…</div>
          </div>
        )}

        {/* TAB 1: CLEAN TAPE */}
        {!loading && tab === 'clean' && (
          <section className="table-card">
            <div className="table-header-bar">
              <div>
                <h2>Clean Tape — живой поток капитала сегодня</h2>
                <div className="table-sub">
                  Сгруппировано по событиям · только {config?.allowed_quote_tiers.join('/')} · prob{' '}
                  {fmtPct(config?.prob_min, 0)}–{fmtPct(config?.prob_max, 0)} · spread ≤{' '}
                  {fmtCents(config?.max_spread)} · vol 24h ≥ {fmtUsd(config?.min_volume_24hr)}
                </div>
              </div>
            </div>
            {cleanTape.length === 0 ? (
              <div className="empty-state">
                <strong>Нет событий под текущие фильтры</strong>
                Нажмите «Обновить pdata» или переключите пресет на Wide.
              </div>
            ) : (
              <div className="table-scroll">
                <table className="radar-table">
                  <thead>
                    <tr>
                      <th>Биржа</th>
                      <th>Событие / лидирующий исход</th>
                      <th className="num">Prob / Δ24ч</th>
                      <th className="num">Vol 24ч / Δvol</th>
                      <th className="num">Спред</th>
                      <th className="num">Глубина / Liq</th>
                      <th className="num">IRR / Экспирация</th>
                      <th>24ч</th>
                      <th className="num">Возраст</th>
                      <th></th>
                    </tr>
                  </thead>
                  <tbody>
                    {cleanTape.map((ev) => {
                      const evKey = `${ev.source}:${ev.event_id}`;
                      const expanded = Boolean(expandedEvents[evKey]);
                      const lead = ev.lead_market;
                      const leadKey = `${lead.source}:${lead.market_id}`;
                      const live = liveQuotes[leadKey];

                      return (
                        <Fragment key={evKey}>
                          <tr>
                            <td>
                              <VenueBadge source={ev.source} />
                            </td>
                            <td className="event-cell">
                              <div className="event-title-row">
                                {ev.market_count > 1 && (
                                  <button
                                    className="expand-btn"
                                    onClick={() => toggleExpand(evKey)}
                                    title="Раскрыть дочерние исходы"
                                  >
                                    {expanded ? '−' : '+'}
                                  </button>
                                )}
                                <div>
                                  <a
                                    href={ev.venue_url || ev.pdata_url || '#'}
                                    target="_blank"
                                    rel="noreferrer"
                                    className="event-title"
                                  >
                                    {ev.title}
                                  </a>
                                  {(() => {
                                    const sub = (lead.outcome_label || lead.question || '').trim();
                                    const sameAsTitle = sub.toLowerCase() === ev.title.trim().toLowerCase();
                                    if (sameAsTitle && ev.market_count <= 1) return null;
                                    return (
                                      <div className="event-outcome">
                                        {!sameAsTitle && sub}
                                        {ev.market_count > 1 && (
                                          <span className="delta-muted">
                                            {!sameAsTitle ? ' ' : ''}(+{ev.market_count - 1} исх.)
                                          </span>
                                        )}
                                      </div>
                                    );
                                  })()}
                                  <div className="tag-row">
                                    {ev.categories.slice(0, 3).map((c) => (
                                      <span key={c} className="badge badge-cat">
                                        {c}
                                      </span>
                                    ))}
                                  </div>
                                  {live && <LiveQuoteStrip quote={live} />}
                                </div>
                              </div>
                            </td>
                            <td className="num">
                              <strong>{fmtPct(lead.probability)}</strong>
                              <span className="sub-val">
                                <DeltaText value={lead.prob_24h_change} format="pp" />
                              </span>
                            </td>
                            <td className="num">
                              <strong>{fmtUsd(ev.total_volume_24hr)}</strong>
                              <span className="sub-val">
                                <DeltaText value={ev.total_volume_24h_change} format="usd" />
                              </span>
                            </td>
                            <td className="num">{fmtCents(lead.spread)}</td>
                            <td className="num">
                              {fmtUsd(lead.depth_metric_usd)}
                              <span className="sub-val">{lead.depth_metric_label}</span>
                            </td>
                            <td className="num">
                              <strong>{fmtIrr(lead.annualized_irr_pct)}</strong>
                              <span className="sub-val">{fmtEndDate(lead.end_date)}</span>
                            </td>
                            <td>
                              <Sparkline points={lead.chart_24h} delta={lead.prob_24h_change} />
                            </td>
                            <td className="num delta-muted">
                              {lead.snapshot_age_min !== null ? `${lead.snapshot_age_min.toFixed(0)}м` : '—'}
                            </td>
                            <td className="actions-cell">
                              <button
                                className="btn btn-xs"
                                disabled={Boolean(loadingLiveKey[leadKey])}
                                onClick={() => handleCheckLiveBook(lead.source, lead.market_id)}
                                title="Запросить живой стакан напрямую с биржи"
                              >
                                {loadingLiveKey[leadKey] ? '…' : 'Live'}
                              </button>
                              <button
                                className="btn btn-xs btn-ghost"
                                onClick={() =>
                                  setSimilarTarget({
                                    source: ev.source,
                                    eventId: ev.event_id,
                                    title: ev.title,
                                  })
                                }
                                title="Показать смежные рынки (/similar)"
                              >
                                Кластер
                              </button>
                              {ev.pdata_url && (
                                <a
                                  className="btn btn-xs btn-ghost"
                                  href={ev.pdata_url}
                                  target="_blank"
                                  rel="noreferrer"
                                  title="Открыть на pdata.world"
                                >
                                  ↗
                                </a>
                              )}
                              <button
                                className="btn btn-xs btn-ghost"
                                onClick={() => handleMute(ev.source, ev.event_id, ev.title)}
                                title="Скрыть событие"
                                aria-label="Скрыть событие"
                              >
                                ✕
                              </button>
                            </td>
                          </tr>

                          {expanded &&
                            ev.markets.map((m) => {
                              const mKey = `${m.source}:${m.market_id}`;
                              const mLive = liveQuotes[mKey];
                              return (
                                <tr key={mKey} className="child-row">
                                  <td></td>
                                  <td className="event-cell" style={{ paddingLeft: 28 }}>
                                    <div>
                                      <span className="mono delta-muted">└ </span>
                                      <a
                                        href={m.venue_url || m.pdata_url || '#'}
                                        target="_blank"
                                        rel="noreferrer"
                                        className="event-title"
                                        style={{ fontWeight: 500 }}
                                      >
                                        {m.outcome_label || m.question}
                                      </a>
                                      {mLive && <LiveQuoteStrip quote={mLive} />}
                                    </div>
                                  </td>
                                  <td className="num">
                                    {fmtPct(m.probability)}
                                    <span className="sub-val">
                                      <DeltaText value={m.prob_24h_change} format="pp" />
                                    </span>
                                  </td>
                                  <td className="num">
                                    {fmtUsd(m.volume_24hr)}
                                    <span className="sub-val">
                                      <DeltaText value={m.volume_24h_change} format="usd" />
                                    </span>
                                  </td>
                                  <td className="num">{fmtCents(m.spread)}</td>
                                  <td className="num">
                                    {fmtUsd(m.depth_metric_usd)}
                                    <span className="sub-val">{m.depth_metric_label}</span>
                                  </td>
                                  <td className="num">
                                    {fmtIrr(m.annualized_irr_pct)}
                                    <span className="sub-val">{fmtEndDate(m.end_date)}</span>
                                  </td>
                                  <td>
                                    <Sparkline points={m.chart_24h} delta={m.prob_24h_change} />
                                  </td>
                                  <td className="num delta-muted">
                                    {m.snapshot_age_min !== null ? `${m.snapshot_age_min.toFixed(0)}м` : '—'}
                                  </td>
                                  <td className="actions-cell">
                                    <button
                                      className="btn btn-xs"
                                      disabled={Boolean(loadingLiveKey[mKey])}
                                      onClick={() => handleCheckLiveBook(m.source, m.market_id)}
                                    >
                                      {loadingLiveKey[mKey] ? '…' : 'Live'}
                                    </button>
                                  </td>
                                </tr>
                              );
                            })}
                        </Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        )}

        {/* TAB 2: AWAKENING / VOLUME SURGE */}
        {!loading && tab === 'awakening' && (
          <section className="table-card">
            <div className="table-header-bar">
              <div>
                <h2>Awakening — пробуждающиеся зрелые рынки</h2>
                <div className="table-sub">
                  Возраст ≥ {config?.awakening_min_age_hours}ч (новые листинги исключены) · явные причины
                  триггера без скрытых весов
                </div>
              </div>
            </div>
            {awakening.length === 0 ? (
              <div className="empty-state">
                <strong>Сейчас нет сильных всплесков</strong>
                Пороги Awakening можно скорректировать во вкладке «Настройки и архив».
              </div>
            ) : (
              <div className="table-scroll">
                <table className="radar-table">
                  <thead>
                    <tr>
                      <th>Биржа</th>
                      <th>Событие / причины триггера</th>
                      <th className="num">Prob / Δ24ч</th>
                      <th className="num">Vol 24ч / Δvol</th>
                      <th className="num">Ускорение</th>
                      <th className="num">Спред / Глубина</th>
                      <th className="num">IRR</th>
                      <th>24ч</th>
                      <th></th>
                    </tr>
                  </thead>
                  <tbody>
                    {awakening.map((m) => {
                      const key = `${m.source}:${m.market_id}`;
                      const live = liveQuotes[key];
                      return (
                        <tr key={key}>
                          <td>
                            <VenueBadge source={m.source} />
                          </td>
                          <td className="event-cell">
                            <a
                              href={m.venue_url || m.pdata_url || '#'}
                              target="_blank"
                              rel="noreferrer"
                              className="event-title"
                            >
                              {m.event_title}
                            </a>
                            <div className="event-outcome">{m.outcome_label || m.question}</div>
                            <div className="tag-row">
                              {m.trigger_reasons.map((r) => (
                                <span key={r} className="badge badge-trigger">
                                  {r}
                                </span>
                              ))}
                              {m.categories.slice(0, 2).map((c) => (
                                <span key={c} className="badge badge-cat">
                                  {c}
                                </span>
                              ))}
                            </div>
                            {live && <LiveQuoteStrip quote={live} />}
                          </td>
                          <td className="num">
                            <strong>{fmtPct(m.probability)}</strong>
                            <span className="sub-val">
                              <DeltaText value={m.prob_24h_change} format="pp" />
                            </span>
                          </td>
                          <td className="num">
                            <strong>{fmtUsd(m.volume_24hr)}</strong>
                            <span className="sub-val">
                              <DeltaText value={m.volume_24h_change} format="usd" />
                            </span>
                          </td>
                          <td className="num">
                            <strong>{m.vol_accel_ratio ? `${m.vol_accel_ratio.toFixed(1)}×` : '—'}</strong>
                            <span className="sub-val">
                              {m.fresh_vol_share ? `${Math.round(m.fresh_vol_share * 100)}% total` : '—'}
                            </span>
                          </td>
                          <td className="num">
                            {fmtCents(m.spread)}
                            <span className="sub-val">
                              {fmtUsd(m.depth_metric_usd)} {m.depth_metric_label}
                            </span>
                          </td>
                          <td className="num">
                            {fmtIrr(m.annualized_irr_pct)}
                            <span className="sub-val">{fmtEndDate(m.end_date)}</span>
                          </td>
                          <td>
                            <Sparkline points={m.chart_24h} delta={m.prob_24h_change} />
                          </td>
                          <td className="actions-cell">
                            <button
                              className="btn btn-xs"
                              disabled={Boolean(loadingLiveKey[key])}
                              onClick={() => handleCheckLiveBook(m.source, m.market_id)}
                            >
                              {loadingLiveKey[key] ? '…' : 'Live'}
                            </button>
                            <button
                              className="btn btn-xs btn-ghost"
                              onClick={() =>
                                setSimilarTarget({
                                  source: m.source,
                                  eventId: m.event_id,
                                  title: m.event_title,
                                })
                              }
                            >
                              Кластер
                            </button>
                            <button
                              className="btn btn-xs btn-ghost"
                              onClick={() => handleMute(m.source, m.event_id, m.event_title)}
                            >
                              Скрыть
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        )}

        {/* TAB 3: FRESH LISTINGS */}
        {!loading && tab === 'fresh' && (
          <section className="table-card">
            <div className="table-header-bar">
              <div>
                <h2>Fresh Listings — очередь ресёрча новых рынков</h2>
                <div className="table-sub">
                  Листинг за последние {config?.fresh_max_age_hours}ч · vol 24h ≥{' '}
                  {fmtUsd(config?.fresh_min_volume_24hr)} · tier: {config?.fresh_allowed_quote_tiers.join(', ')}
                </div>
              </div>
            </div>
            {freshListings.length === 0 ? (
              <div className="empty-state">
                <strong>Новых рынков под заданный порог объёма нет</strong>
                Попробуйте пресет Wide или проверьте позже.
              </div>
            ) : (
              <div className="table-scroll">
                <table className="radar-table">
                  <thead>
                    <tr>
                      <th>Биржа</th>
                      <th>Событие / исход</th>
                      <th className="num">С листинга</th>
                      <th>Качество</th>
                      <th className="num">Prob</th>
                      <th className="num">Vol 24ч</th>
                      <th className="num">Спред</th>
                      <th className="num">Экспирация</th>
                      <th></th>
                    </tr>
                  </thead>
                  <tbody>
                    {freshListings.map((m) => {
                      const key = `${m.source}:${m.market_id}`;
                      const live = liveQuotes[key];
                      return (
                        <tr key={key}>
                          <td>
                            <VenueBadge source={m.source} />
                          </td>
                          <td className="event-cell">
                            <a
                              href={m.venue_url || m.pdata_url || '#'}
                              target="_blank"
                              rel="noreferrer"
                              className="event-title"
                            >
                              {m.event_title}
                            </a>
                            <div className="event-outcome">{m.outcome_label || m.question}</div>
                            <div className="tag-row">
                              {m.categories.slice(0, 3).map((c) => (
                                <span key={c} className="badge badge-cat">
                                  {c}
                                </span>
                              ))}
                            </div>
                            {live && <LiveQuoteStrip quote={live} />}
                          </td>
                          <td className="num">
                            <strong>{fmtAge(m.age_hours)}</strong>
                          </td>
                          <td>
                            <span
                              className={`badge ${
                                m.quote_tier === 'firm' ? 'badge-firm' : 'badge-indicative'
                              }`}
                            >
                              {m.quote_tier || '—'}
                            </span>
                          </td>
                          <td className="num">
                            <strong>{fmtPct(m.probability)}</strong>
                          </td>
                          <td className="num">
                            <strong>{fmtUsd(m.volume_24hr)}</strong>
                          </td>
                          <td className="num">{fmtCents(m.spread)}</td>
                          <td className="num">{fmtEndDate(m.end_date)}</td>
                          <td className="actions-cell">
                            <button
                              className="btn btn-xs"
                              disabled={Boolean(loadingLiveKey[key])}
                              onClick={() => handleCheckLiveBook(m.source, m.market_id)}
                            >
                              {loadingLiveKey[key] ? '…' : 'Live'}
                            </button>
                            {m.pdata_url && (
                              <a
                                className="btn btn-xs btn-ghost"
                                href={m.pdata_url}
                                target="_blank"
                                rel="noreferrer"
                              >
                                Правила ↗
                              </a>
                            )}
                            <button
                              className="btn btn-xs btn-ghost"
                              onClick={() => handleMute(m.source, m.event_id, m.event_title)}
                            >
                              Скрыть
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        )}

        {/* TAB 4: DISCREPANCY & ROUTING */}
        {!loading && tab === 'discrepancy' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
            {/* Part A: Kalshi vs Polymarket Pairs */}
            <section className="table-card">
              <div className="table-header-bar">
                <div>
                  <h2>Smart Order Routing: Polymarket vs Kalshi ({pairs.length})</h2>
                  <div className="table-sub">
                    Сопоставленные пары с гэпом ≥ {fmtPct(config?.discrepancy_min_gap, 0)}. Обязательно
                    сверяйте правила резолва (UMA vs CFTC) и Δ дат экспирации.
                  </div>
                </div>
                <button
                  id="btn-verify-pairs"
                  className="btn btn-primary"
                  disabled={verifyingPairs}
                  onClick={handleVerifyAllPairs}
                >
                  {verifyingPairs ? 'Проверка стаканов…' : 'Перепроверить живые стаканы'}
                </button>
              </div>
              {pairs.length === 0 ? (
                <div className="empty-state">
                  <strong>Нет пар с расхождением выше порога</strong>
                </div>
              ) : (
                <div className="table-scroll">
                  <table className="radar-table">
                    <thead>
                      <tr>
                        <th>Вопрос / исход</th>
                        <th className="num">Polymarket</th>
                        <th className="num">Kalshi</th>
                        <th className="num">Гэп (pdata / live)</th>
                        <th className="num">Исполн. edge</th>
                        <th className="num">Годовой IRR</th>
                        <th className="num">Δ дат / Экспирация</th>
                      </tr>
                    </thead>
                    <tbody>
                      {pairs.map((p, idx) => (
                        <tr key={`${p.left.market_id}-${p.right.market_id}-${idx}`}>
                          <td className="event-cell">
                            <div className="event-title">{p.question}</div>
                            {p.outcome && <div className="event-outcome">Исход: {p.outcome}</div>}
                            <div className="tag-row">
                              {p.cheaper_venue && (
                                <span className="badge badge-firm">
                                  Дешевле: {p.cheaper_venue}
                                </span>
                              )}
                              {p.end_date_warning && (
                                <span className="badge badge-warn">
                                  ⚠ Δend_date {p.end_date_diff_days}д
                                </span>
                              )}
                              {p.categories.slice(0, 2).map((c) => (
                                <span key={c} className="badge badge-cat">
                                  {c}
                                </span>
                              ))}
                            </div>
                          </td>
                          <td className="num">
                            <a
                              href={p.left.venue_url || p.left.pdata_url || '#'}
                              target="_blank"
                              rel="noreferrer"
                            >
                              <strong>{fmtPct(p.left.live_quote?.midpoint ?? p.left.probability)}</strong>
                            </a>
                            <span className="sub-val">
                              {p.left.live_quote && !p.left.live_quote.error
                                ? `LIVE ${fmtCents(p.left.live_quote.best_bid)}/${fmtCents(p.left.live_quote.best_ask)} (${fmtUsd(p.left.live_quote.ask_size_usd)})`
                                : `${fmtCents(p.left.best_bid)}/${fmtCents(p.left.best_ask)} · vol ${fmtUsd(p.left.volume_24hr)}`}
                            </span>
                          </td>
                          <td className="num">
                            <a
                              href={p.right.venue_url || p.right.pdata_url || '#'}
                              target="_blank"
                              rel="noreferrer"
                            >
                              <strong>{fmtPct(p.right.live_quote?.midpoint ?? p.right.probability)}</strong>
                            </a>
                            <span className="sub-val">
                              {p.right.live_quote && !p.right.live_quote.error
                                ? `LIVE ${fmtCents(p.right.live_quote.best_bid)}/${fmtCents(p.right.live_quote.best_ask)} (${fmtUsd(p.right.live_quote.bid_size_usd)})`
                                : `${fmtCents(p.right.best_bid)}/${fmtCents(p.right.best_ask)} · vol ${fmtUsd(p.right.volume_24hr)}`}
                            </span>
                          </td>
                          <td className="num">
                            <strong>{fmtPct(p.live_gap ?? p.pdata_gap)}</strong>
                            {p.live_gap !== null && (
                              <span className="sub-val">pdata: {fmtPct(p.pdata_gap)}</span>
                            )}
                          </td>
                          <td className="num">
                            {p.live_executable_edge !== null ? (
                              <span className={p.live_executable_edge > 0 ? 'delta-pos' : 'delta-neg'}>
                                {fmtPct(p.live_executable_edge)}
                              </span>
                            ) : (
                              <span className="delta-muted">нажм. Live</span>
                            )}
                          </td>
                          <td className="num">
                            <strong>{fmtIrr(p.live_irr_pct ?? p.gross_irr_pct)}</strong>
                            <span className="sub-val">
                              {p.days_to_end ? `${Math.round(p.days_to_end)}д` : '—'}
                            </span>
                          </td>
                          <td className="num">
                            <span className={p.end_date_warning ? 'delta-neg' : 'delta-muted'}>
                              {p.end_date_diff_days !== null ? `Δ ${p.end_date_diff_days}д` : '—'}
                            </span>
                            <span className="sub-val">
                              {fmtEndDate(p.left.end_date)} / {fmtEndDate(p.right.end_date)}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            {/* Part B: Date Monotonicity Violations */}
            <section className="table-card">
              <div className="table-header-bar">
                <div>
                  <h2>Нарушения монотонности сроков ({monotonicity.length})</h2>
                  <div className="table-sub">
                    Кумулятивные контракты одного события, где P(раньше) &gt; P(позже) ≥{' '}
                    {fmtPct(config?.monotonicity_min_violation, 0)} — проверяйте формулировки правил.
                  </div>
                </div>
              </div>
              {monotonicity.length === 0 ? (
                <div className="empty-state">Нарушений монотонности по текущим рынкам не обнаружено.</div>
              ) : (
                <div className="table-scroll">
                  <table className="radar-table">
                    <thead>
                      <tr>
                        <th>Биржа</th>
                        <th>Событие</th>
                        <th>Ранний срок</th>
                        <th>Поздний срок</th>
                        <th className="num">Перекос</th>
                        <th></th>
                      </tr>
                    </thead>
                    <tbody>
                      {monotonicity.map((v, i) => (
                        <tr key={`${v.event_id}-${i}`}>
                          <td>
                            <VenueBadge source={v.source} />
                          </td>
                          <td className="event-cell">
                            <div className="event-title">{v.event_title}</div>
                            <div className="tag-row">
                              {v.categories.slice(0, 2).map((c) => (
                                <span key={c} className="badge badge-cat">
                                  {c}
                                </span>
                              ))}
                            </div>
                          </td>
                          <td className="mono">
                            {v.earlier_deadline}: <strong>{fmtPct(v.earlier_market.probability)}</strong>
                            <span className="sub-val">
                              {v.earlier_market.outcome_label || v.earlier_market.question}
                            </span>
                          </td>
                          <td className="mono">
                            {v.later_deadline}: <strong>{fmtPct(v.later_market.probability)}</strong>
                            <span className="sub-val">
                              {v.later_market.outcome_label || v.later_market.question}
                            </span>
                          </td>
                          <td className="num">
                            <span className="badge badge-warn">+{v.violation_pp.toFixed(1)}pp</span>
                          </td>
                          <td className="actions-cell">
                            {v.pdata_url && (
                              <a
                                className="btn btn-xs"
                                href={v.pdata_url}
                                target="_blank"
                                rel="noreferrer"
                              >
                                Проверить ↗
                              </a>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </div>
        )}

        {/* TAB 5: SETTINGS & ARCHIVE */}
        {!loading && tab === 'settings' && config && (
          <SettingsView
            config={config}
            status={status}
            muted={muted}
            onSaved={(next) => {
              setConfig(next);
              void loadAll();
            }}
            onUnmute={handleUnmute}
            onNotify={notify}
          />
        )}
      </main>

      <SimilarDrawer target={similarTarget} onClose={() => setSimilarTarget(null)} />
      {toast && <div className="toast">{toast}</div>}
    </div>
  );
}
