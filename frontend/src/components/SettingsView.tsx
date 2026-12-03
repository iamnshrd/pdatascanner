import { useState } from 'react';
import { api } from '../api';
import type { FilterConfig, MutedEvent, StatusResponse } from '../types';

interface SettingsViewProps {
  config: FilterConfig;
  status: StatusResponse | null;
  muted: MutedEvent[];
  onSaved: (next: FilterConfig) => void;
  onUnmute: (source: string, eventId: string) => Promise<void>;
  onNotify: (msg: string) => void;
}

export function SettingsView({
  config,
  status,
  muted,
  onSaved,
  onUnmute,
  onNotify,
}: SettingsViewProps) {
  const [draft, setDraft] = useState<FilterConfig>(config);
  const [digestTimesRaw, setDigestTimesRaw] = useState(config.tg_digest_times.join(', '));
  const [saving, setSaving] = useState(false);
  const [digestTesting, setDigestTesting] = useState(false);

  const setNum = <K extends keyof FilterConfig>(key: K, value: string) => {
    const n = Number(value);
    if (!Number.isNaN(n)) {
      setDraft((prev) => ({ ...prev, [key]: n, preset_name: 'custom' }));
    }
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      const times = digestTimesRaw
        .split(',')
        .map((s) => s.trim())
        .filter((s) => /^\d{1,2}:\d{2}$/.test(s));
      const next = await api.saveSettings({
        ...draft,
        tg_digest_times: times.length > 0 ? times : ['09:00', '20:00'],
      });
      setDraft(next);
      onSaved(next);
      onNotify('Настройки сохранены и применены');
    } catch (err) {
      onNotify(`Ошибка сохранения: ${String(err)}`);
    } finally {
      setSaving(false);
    }
  };

  const handleTestDigest = async () => {
    setDigestTesting(true);
    try {
      const res = await api.testDigest();
      if (res.sent) {
        onNotify('Тестовый дайджест отправлен в Telegram');
      } else {
        onNotify(res.reason || 'Telegram не настроен в .env');
      }
    } catch (err) {
      onNotify(`Ошибка отправки дайджеста: ${String(err)}`);
    } finally {
      setDigestTesting(false);
    }
  };

  const arch = status?.archive;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <div className="controls-row">
        <div>
          <h2 style={{ margin: 0, fontSize: 16 }}>Настройки сканера, Telegram и архитектуры сбора</h2>
          <div className="table-sub">
            Все пороги применяются мгновенно к 4 вкладкам радара и перепланируют дайджест Telegram.
          </div>
        </div>
        <button className="btn btn-primary" disabled={saving} onClick={handleSave}>
          {saving ? 'Сохранение…' : 'Сохранить настройки'}
        </button>
      </div>

      <div className="settings-grid">
        {/* Clean Tape & Awakening */}
        <section className="panel-card">
          <h3>Clean Tape и пороги торгуемости</h3>
          <div className="field-grid">
            <div className="field">
              <label>Мин. объём 24ч (USD)</label>
              <input
                type="number"
                step="1000"
                value={draft.min_volume_24hr}
                onChange={(e) => setNum('min_volume_24hr', e.target.value)}
              />
            </div>
            <div className="field">
              <label>Макс. спред (доля, напр. 0.04 = 4¢)</label>
              <input
                type="number"
                step="0.005"
                value={draft.max_spread}
                onChange={(e) => setNum('max_spread', e.target.value)}
              />
            </div>
            <div className="field">
              <label>Мин. вероятность (0–1)</label>
              <input
                type="number"
                step="0.01"
                value={draft.prob_min}
                onChange={(e) => setNum('prob_min', e.target.value)}
              />
            </div>
            <div className="field">
              <label>Макс. вероятность (0–1)</label>
              <input
                type="number"
                step="0.01"
                value={draft.prob_max}
                onChange={(e) => setNum('prob_max', e.target.value)}
              />
            </div>
            <div className="field">
              <label>Kalshi мин. глубина стакана (USD)</label>
              <input
                type="number"
                step="50"
                value={draft.kalshi_min_depth_usd}
                onChange={(e) => setNum('kalshi_min_depth_usd', e.target.value)}
              />
            </div>
            <div className="field">
              <label>Polymarket мин. liquidity (USD)</label>
              <input
                type="number"
                step="500"
                value={draft.polymarket_min_liquidity_usd}
                onChange={(e) => setNum('polymarket_min_liquidity_usd', e.target.value)}
              />
            </div>
            <div className="field">
              <label>Мин. часов до экспирации</label>
              <input
                type="number"
                step="12"
                value={draft.min_hours_to_end}
                onChange={(e) => setNum('min_hours_to_end', e.target.value)}
              />
            </div>
            <div className="field">
              <label>Discrepancy мин. гэп (0–1)</label>
              <input
                type="number"
                step="0.01"
                value={draft.discrepancy_min_gap}
                onChange={(e) => setNum('discrepancy_min_gap', e.target.value)}
              />
            </div>
          </div>
        </section>

        {/* Awakening & Fresh */}
        <section className="panel-card">
          <h3>Awakening и Fresh Listings</h3>
          <div className="field-grid">
            <div className="field">
              <label>Awakening: мин. возраст рынка (ч)</label>
              <input
                type="number"
                step="12"
                value={draft.awakening_min_age_hours}
                onChange={(e) => setNum('awakening_min_age_hours', e.target.value)}
              />
            </div>
            <div className="field">
              <label>Awakening: ускорение объёма (×)</label>
              <input
                type="number"
                step="0.1"
                value={draft.awakening_min_vol_accel_ratio}
                onChange={(e) => setNum('awakening_min_vol_accel_ratio', e.target.value)}
              />
            </div>
            <div className="field">
              <label>Awakening: мин. Δvol 24ч (USD)</label>
              <input
                type="number"
                step="1000"
                value={draft.awakening_min_vol_24h_change}
                onChange={(e) => setNum('awakening_min_vol_24h_change', e.target.value)}
              />
            </div>
            <div className="field">
              <label>Awakening: мин. |Δprob| (0–1)</label>
              <input
                type="number"
                step="0.01"
                value={draft.awakening_min_abs_prob_change}
                onChange={(e) => setNum('awakening_min_abs_prob_change', e.target.value)}
              />
            </div>
            <div className="field">
              <label>Fresh: макс. возраст (ч)</label>
              <input
                type="number"
                step="6"
                value={draft.fresh_max_age_hours}
                onChange={(e) => setNum('fresh_max_age_hours', e.target.value)}
              />
            </div>
            <div className="field">
              <label>Fresh: мин. объём 24ч (USD)</label>
              <input
                type="number"
                step="500"
                value={draft.fresh_min_volume_24hr}
                onChange={(e) => setNum('fresh_min_volume_24hr', e.target.value)}
              />
            </div>
            <div className="field">
              <label>Fresh: макс. спред (0–1)</label>
              <input
                type="number"
                step="0.01"
                value={draft.fresh_max_spread}
                onChange={(e) => setNum('fresh_max_spread', e.target.value)}
              />
            </div>
            <div className="field">
              <label>Монотонность: мин. перекос (0–1)</label>
              <input
                type="number"
                step="0.01"
                value={draft.monotonicity_min_violation}
                onChange={(e) => setNum('monotonicity_min_violation', e.target.value)}
              />
            </div>
          </div>
        </section>

        {/* Telegram */}
        <section className="panel-card">
          <h3>Telegram-алерты и дайджест</h3>
          <div className="archive-banner">
            Статус бота:{' '}
            <strong>{status?.telegram.configured ? 'Подключён (.env)' : 'Не настроен (добавьте токен в .env)'}</strong>
            <br />
            Команды бота: <span className="mono">/status · /digest · /top · /mute · /unmute</span>
          </div>
          <div className="toggle-row">
            <div>
              <strong>Мгновенные Awakening-алерты</strong>
              <div className="toggle-desc">С обязательной проверкой живого стакана биржи</div>
            </div>
            <input
              type="checkbox"
              checked={draft.tg_awakening_enabled}
              onChange={(e) => setDraft({ ...draft, tg_awakening_enabled: e.target.checked })}
            />
          </div>
          <div className="toggle-row">
            <div>
              <strong>Плановый дайджест</strong>
              <div className="toggle-desc">Сводка Clean Tape, Awakening и Fresh Listings</div>
            </div>
            <input
              type="checkbox"
              checked={draft.tg_digest_enabled}
              onChange={(e) => setDraft({ ...draft, tg_digest_enabled: e.target.checked })}
            />
          </div>
          <div className="field-grid">
            <div className="field">
              <label>TG Awakening мин. vol 24h (USD)</label>
              <input
                type="number"
                step="5000"
                value={draft.tg_awakening_min_vol_24hr}
                onChange={(e) => setNum('tg_awakening_min_vol_24hr', e.target.value)}
              />
            </div>
            <div className="field">
              <label>Cooldown на событие (часы)</label>
              <input
                type="number"
                step="0.5"
                value={draft.tg_cooldown_hours}
                onChange={(e) => setNum('tg_cooldown_hours', e.target.value)}
              />
            </div>
            <div className="field">
              <label>Время дайджеста (через запятую)</label>
              <input
                type="text"
                value={digestTimesRaw}
                onChange={(e) => setDigestTimesRaw(e.target.value)}
                placeholder="09:00, 20:00"
              />
            </div>
            <div className="field">
              <label>Таймзона (IANA)</label>
              <input
                type="text"
                value={draft.tg_timezone}
                onChange={(e) => setDraft({ ...draft, tg_timezone: e.target.value })}
                placeholder="Europe/Moscow"
              />
            </div>
          </div>
          <div>
            <button className="btn btn-xs" disabled={digestTesting} onClick={handleTestDigest}>
              {digestTesting ? 'Отправка…' : 'Отправить тестовый дайджест'}
            </button>
          </div>
        </section>

        {/* Data Collection Architecture Status */}
        <section className="panel-card">
          <h3>Архитектура сбора данных и Google Drive</h3>
          <div className="archive-banner">
            <strong>
              {arch?.archive_enabled
                ? 'Сбор исторических данных ВКЛЮЧЁН'
                : 'Сбор исторических данных выключен (архитектура готова)'}
            </strong>
            <div style={{ marginTop: 4 }}>
              Схема SQLite (snapshots, signals, paper-tape T+30m/+2h/+24h/+72h, resolved outcomes),
              экспорт ZSTD Parquet и OAuth 2.0 загрузчик Google Drive уже заложены в коде, но
              остаются в режиме NO-OP, пока вы не включите их ниже или в <span className="mono">.env</span>.
            </div>
          </div>
          <div className="toggle-row">
            <div>
              <strong>Включить сбор архива (ARCHIVE_ENABLED)</strong>
              <div className="toggle-desc">Снимки рынков + paper-tape + nightly bulk resolved</div>
            </div>
            <input
              type="checkbox"
              checked={draft.archive_enabled}
              onChange={(e) => setDraft({ ...draft, archive_enabled: e.target.checked })}
            />
          </div>
          <div className="toggle-row">
            <div>
              <strong>Автовыгрузка Parquet на Google Drive</strong>
              <div className="toggle-desc">Требует token.json (scripts/auth_gdrive.py) и GDRIVE_FOLDER_ID</div>
            </div>
            <input
              type="checkbox"
              checked={draft.gdrive_upload_enabled}
              disabled={!draft.archive_enabled}
              onChange={(e) => setDraft({ ...draft, gdrive_upload_enabled: e.target.checked })}
            />
          </div>
          {arch && (
            <dl className="kv-list">
              <dt>Локальная SQLite</dt>
              <dd>{arch.db_size_mb} MB (ротация {arch.local_retention_days}д)</dd>
              <dt>market_snapshots / signals_log</dt>
              <dd>
                {arch.table_counts.market_snapshots ?? 0} / {arch.table_counts.signals_log ?? 0}
              </dd>
              <dt>paper_tape_checks / resolved</dt>
              <dd>
                {arch.table_counts.paper_tape_checks ?? 0} / {arch.table_counts.resolved_outcomes ?? 0}
              </dd>
              <dt>Google Drive OAuth token.json</dt>
              <dd>{arch.gdrive_readiness.token_present ? 'найден' : 'не создан'}</dd>
              <dt>GDRIVE_FOLDER_ID</dt>
              <dd>{arch.gdrive_readiness.folder_id_set ? 'задан' : 'не задан'}</dd>
            </dl>
          )}
        </section>
      </div>

      {/* Muted Events */}
      <section className="table-card">
        <div className="table-header-bar">
          <div>
            <h2>Скрытые события (Muted · {muted.length})</h2>
            <div className="table-sub">События, исключённые из всех 4 экранов и Telegram-алертов</div>
          </div>
        </div>
        {muted.length === 0 ? (
          <div className="empty-state">Нет скрытых событий.</div>
        ) : (
          <div className="table-scroll">
            <table className="radar-table">
              <thead>
                <tr>
                  <th>Площадка</th>
                  <th>Событие</th>
                  <th>Причина</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {muted.map((m) => (
                  <tr key={`${m.source}:${m.event_id}`}>
                    <td>
                      <span className={m.source === 'polymarket' ? 'badge badge-poly' : 'badge badge-kalshi'}>
                        {m.source}
                      </span>
                    </td>
                    <td>
                      <strong>{m.title || m.event_id}</strong>
                      <span className="sub-val mono">{m.event_id}</span>
                    </td>
                    <td className="delta-muted">{m.reason || '—'}</td>
                    <td className="actions-cell">
                      <button className="btn btn-xs" onClick={() => onUnmute(m.source, m.event_id)}>
                        Вернуть
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
