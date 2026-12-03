# pdatascanner

Радар рынков предсказаний (**Polymarket + Kalshi**) на базе публичного API `pdata.world` (`v2.21.0`) с прямой перепроверкой живых стаканов бирж, веб-дашбордом, Telegram-ботом и заложенной (выключенной по умолчанию) архитектурой архивного сбора данных в SQLite + Parquet + Google Drive.

## Что внутри

- **4 экрана веб-дашборда:**
  1. **Clean Tape** — живые события дня с группировкой дочерних исходов, `vol 24h`, `Δvol 24h`, `Δprob 24h`, спредом, глубиной/ликвидностью (с учётом различий полей Kalshi и Polymarket), годовым `IRR`, спарклайнами и кнопками **Live** (прямой запрос стакана биржи), **Кластер** (`/similar`) и **Скрыть**.
  2. **Awakening** — зрелые рынки (`≥ 48ч`) с ускорением объёма и/или сдвигом вероятности и прозрачными тегами причин.
  3. **Fresh Listings** — отдельная очередь ресёрча новых рынков (`< 48ч`) с бейджами качества (`firm` / `indicative`).
  4. **Discrepancy & Routing** — сопоставление Polymarket vs Kalshi (`/compare/pairs`) с пакетной проверкой живых стаканов, предупреждением о расхождении дат `Δend_date` и расчётом годового `IRR`, плюс детектор нарушений монотонности сроков.
- **Категории по умолчанию (10):** `Politics`, `Elections`, `Economy`, `Finance`, `Business`, `Tech`, `World`, `Commodities`, `Culture`, `Health` (переключаются в UI + пресеты `Strict` / `Balanced` / `Wide`).
- **Telegram-бот:** мгновенные Awakening-алерты (с обязательной перепроверкой живого стакана биржи и cooldown 4–6ч), плановый дайджест и команды `/status`, `/digest`, `/top`, `/mute`, `/unmute`.
- **Архитектура сбора данных (выключена по умолчанию: `ARCHIVE_ENABLED=false`):** таблицы `market_snapshots`, `signals_log`, `paper_tape_checks` (`T+30m/+2h/+24h/+72h`), `resolved_outcomes` (nightly bulk `.jsonl.gz`), экспорт ZSTD Parquet и OAuth 2.0 выгрузка на Google Drive с MD5-проверкой и 14-дневной ротацией локальной SQLite готовы в коде, но находятся в режиме NO-OP, пока вы сами не включите `ARCHIVE_ENABLED=true`.

---

## Быстрый запуск в Docker (локально или на VPS)

```bash
cp .env.example .env
# При необходимости укажите TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID и DASHBOARD_PASSWORD в .env
docker compose up -d --build
```

Дашборд откроется на `http://localhost:8000` (или на порту `APP_PORT` из `.env`).

---

## Локальный запуск для разработки (без Docker)

```bash
# 1. Бэкенд
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --reload --port 8000

# 2. Фронтенд (в другом терминале)
cd frontend
npm install
npm run dev
```

---

## Подключение Telegram-бота

1. Создайте бота через `@BotFather` и скопируйте токен в `TELEGRAM_BOT_TOKEN`.
2. Узнайте свой `chat_id` (например, через `@userinfobot`) и впишите в `TELEGRAM_CHAT_ID`.
3. Расписание дайджеста (`09:00, 20:00`), таймзону и пороги Awakening можно менять прямо на вкладке **Настройки и архив**.

---

## Когда захотите включить сбор данных и выгрузку на Google Drive

1. В Google Cloud Console включите **Google Drive API**, создайте OAuth Client ID (тип **Desktop app**) и сохраните файл как `data/credentials.json`.
2. Выполните однократную авторизацию в браузере:
   ```bash
   python3 scripts/auth_gdrive.py
   ```
   Скрипт сохранит автообновляемый `data/token.json`.
3. Создайте папку на Google Drive, скопируйте её ID из URL в `GDRIVE_FOLDER_ID` в `.env`.
4. Включите `ARCHIVE_ENABLED=true` и `GDRIVE_UPLOAD_ENABLED=true` в `.env` (или прямо в веб-интерфейсе).
