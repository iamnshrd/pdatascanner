import { useEffect, useState } from 'react';
import { api } from '../api';
import { fmtDeltaPp, fmtPct, fmtUsd } from '../format';
import type { SimilarEventItem } from '../types';

interface SimilarDrawerProps {
  target: { source: string; eventId: string; title: string } | null;
  onClose: () => void;
}

export function SimilarDrawer({ target, onClose }: SimilarDrawerProps) {
  const [items, setItems] = useState<SimilarEventItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!target) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .getSimilarEvents(target.source, target.eventId)
      .then((res) => {
        if (!cancelled) setItems(res.similar || []);
      })
      .catch((err) => {
        if (!cancelled) setError(String(err));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [target]);

  if (!target) return null;

  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside className="drawer-panel" onClick={(e) => e.stopPropagation()} aria-label="Смежные рынки">
        <div className="drawer-head">
          <div>
            <div className="tag-row" style={{ marginTop: 0, marginBottom: 4 }}>
              <span className={target.source === 'polymarket' ? 'badge badge-poly' : 'badge badge-kalshi'}>
                {target.source}
              </span>
              <span className="badge badge-cat">кластер /similar</span>
            </div>
            <strong>{target.title}</strong>
          </div>
          <button className="btn btn-xs" onClick={onClose}>
            Закрыть
          </button>
        </div>

        <div className="drawer-body">
          {loading && <div className="delta-muted">Загрузка связанных событий из pdata.world…</div>}
          {error && <div className="live-quote-strip error">{error}</div>}
          {!loading && !error && items.length === 0 && (
            <div className="delta-muted">Связанных событий не найдено.</div>
          )}
          {items.map((item) => (
            <div className="similar-item" key={`${item.source}-${item.id}`}>
              <div className="controls-row" style={{ marginBottom: 4 }}>
                <div className="tag-row" style={{ marginTop: 0 }}>
                  <span className="badge badge-cat">{item.source}</span>
                  {item.is_cross_platform_equiv && <span className="badge badge-firm">↔ equiv</span>}
                  {item.score !== null && (
                    <span className="badge badge-cat mono">sim {(item.score * 100).toFixed(0)}%</span>
                  )}
                </div>
                <span className="mono" style={{ fontSize: 12 }}>
                  vol {fmtUsd(item.volume_24hr)}
                </span>
              </div>
              <div style={{ fontWeight: 600, marginBottom: 4 }}>
                {item.pdata_url ? (
                  <a href={item.pdata_url} target="_blank" rel="noreferrer" className="event-title">
                    {item.title} ↗
                  </a>
                ) : (
                  item.title
                )}
              </div>
              <div className="mono" style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                Лид: {fmtPct(item.prob)} ({fmtDeltaPp(item.prob_24h_change)}) · исходов: {item.market_count}
              </div>
              {item.markets && item.markets.length > 0 && (
                <div style={{ marginTop: 6, fontSize: 11.5, color: 'var(--text-secondary)' }}>
                  {item.markets.slice(0, 3).map((m, i) => (
                    <div key={i} className="mono">
                      └ {m.name}: {fmtPct(m.prob)} ({fmtDeltaPp(m.prob_24h_change)})
                    </div>
                  ))}
                </div>
              )}
            </div>
          ))}
        </div>
      </aside>
    </div>
  );
}
