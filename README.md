# Bitrix Sync Telegram Bot

> Публичный снапшот production MVP: здесь лежит очищенный код двустороннего bridge-а Bitrix24 IM ↔ Telegram forum topics. Production-секреты, окружение и deployment workflows намеренно вынесены за пределы этого публичного репозитория.

## Назначение

`bitrix_sync` — сервис синхронизации Bitrix24 IM-чатов с Telegram-группой, где каждый Bitrix-чат представлен отдельным forum topic-ом.

Сервис работает в двух направлениях:

- **Bitrix24 → Telegram**: читает пользовательские IM-события Bitrix24 через REST polling `im.v2.Event.get`, создаёт/находит Telegram topic и публикует туда сообщения.
- **Telegram → Bitrix24**: принимает Telegram webhook updates, находит связанный topic и отправляет текстовые сообщения, редактирования и одиночные вложения обратно в соответствующий Bitrix24 dialog через REST API.

Bitrix24 исходящие webhooks для основного потока не используются: для пользовательских IM-сообщений нужен пользовательский REST webhook и polling.

## Что реализовано

### Bitrix24 → Telegram

- Polling Bitrix24 IM через `im.v2.Event.subscribe` + `im.v2.Event.get`.
- Persist-first обработка входящих Bitrix events в PostgreSQL.
- Сохранение polling offset после успешной обработки batch-а.
- Ленивое создание Telegram forum topic при первом сообщении из Bitrix-чата.
- Один Bitrix24 IM-chat соответствует одному Telegram topic.
- Private topic name: полное имя собеседника в формате `Фамилия Имя`.
- Existing stale private topic names обновляются при последующих add/edit/delete events.
- Text message add/update/delete:
  - `ONIMV2MESSAGEADD` → `sendMessage` в Telegram topic;
  - `ONIMV2MESSAGEUPDATE` → `editMessageText` связанного Telegram message;
  - `ONIMV2MESSAGEDELETE` → edit связанного Telegram message в зачёркнутый текст + `deleted`.
- Bitrix-origin attachments для новых сообщений:
  - `data.message.params.FILE_ID` парсится как список вложений;
  - `disk.file.get` используется для имени/MIME type, когда доступен Disk scope;
  - `im.v2.File.download` даёт short-lived `downloadUrl`;
  - image/file пересылаются в Telegram как `sendPhoto` / `sendDocument` с caption;
  - если Telegram не может скачать Bitrix URL сам, сервис скачивает файл server-side и отправляет multipart upload.
- Bitrix-origin media edits:
  - если исходное Telegram-сообщение является media и `editMessageText` возвращает `there is no text in the message to edit`, сервис пробует `editMessageCaption`;
  - пустой caption для own Bitrix media не теряет self-marker: остаётся минимальный `↗️ Фамилия Имя`.
- Telegram `message is not modified` считается успешным no-op, чтобы polling offset не застревал.
- Delete payload parser поддерживает и nested `data.message.id`, и top-level `data.messageId`.
- Best-effort снятие Telegram auto-pins после `createForumTopic` / `editForumTopic` через `unpinAllForumTopicMessages`.

### Telegram → Bitrix24

- Telegram webhook endpoint: `POST /webhooks/telegram`.
- Проверка `X-Telegram-Bot-Api-Secret-Token` против `TELEGRAM_WEBHOOK_SECRET`.
- Persist-first сохранение raw Telegram update в PostgreSQL.
- Обработка обычных `message` updates из известных forum topics: текст, caption и одиночные поддержанные вложения.
- Отправка текста в Bitrix через `im.message.add`, одиночных вложений — через `im.v2.File.upload`.
- Сохранение связи Telegram message ↔ Bitrix message в `message_links`.
- Idempotency: повторная доставка webhook-а не создаёт дубль в Bitrix.
- Ignore rules:
  - сообщения от ботов;
  - сообщения вне forum topic;
  - неподдержанные messages без текста/caption и без ровно одного поддержанного вложения;
  - сообщения из неизвестных topic-ов;
  - уже связанные Telegram messages.
- Telegram `edited_message` → Bitrix `im.message.update` для связанных сообщений.
- Telegram-origin attachments:
  - если в Telegram topic-сообщении ровно одно поддержанное вложение, сервис скачивает его через Telegram Bot API и загружает в Bitrix через `im.v2.File.upload`;
  - caption/text отправляется вместе с файлом;
  - если вложений два и больше или сообщение является частью Telegram media group (`media_group_id`), файлы не пересылаются, а в этот же topic отправляется одно служебное сообщение с просьбой прислать один файл/документ за раз.
- Telegram → Bitrix delete реализован через edit marker `[del]` / `[DEL]` / `[Del]`:
  - пользователь редактирует исходное Telegram-сообщение и добавляет `[del]`;
  - сервис вызывает `im.message.delete` по связанному `bitrix_message_id`;
  - `bitrix_message_id` сохраняется для anti-echo;
  - `direction` меняется на `telegram_to_bitrix_deleted`;
  - последующие edits этого Telegram-сообщения без `[del]` игнорируются.

### Anti-echo / idempotency

- `incoming_events` хранит входящие Telegram/Bitrix events и idempotency keys.
- `message_links` связывает Bitrix message id и Telegram message id.
- Bitrix events, соответствующие сообщениям, пришедшим из Telegram, не пересылаются обратно как новые Telegram messages.
- После Telegram delete marker `[del]` Bitrix delete event матчится по сохранённому `bitrix_message_id` и не создаёт эхо-сообщение.

## Формат отображения сообщений в Telegram

Один Telegram topic уже представляет конкретный Bitrix dialog/chat, поэтому название чата не повторяется внутри каждого сообщения. Private и group chats используют один формат текста сообщения; различается только topic title.

Topic title:

- private chat: `Фамилия Имя` собеседника;
- group chat: название Bitrix-чата.

Текст сообщения:

- сообщение из Bitrix: `Фамилия Имя: текст`;
- сообщение владельца Bitrix-аккаунта: `↗️ Фамилия Имя: текст`;
- удалённое сообщение: зачёркнутый исходный текст + italic `deleted`.

Пример:

```text
Иванов Иван: Привет
↗️ Петров Петр: Да, посмотрю
```

## Вложения и media: текущие правила и допущения

Поддержка вложений сейчас намеренно узкая и асимметричная: Bitrix24 → Telegram умеет пересылать одиночные и частично суммаризировать multi-file сообщения, а Telegram → Bitrix пересылает только ровно одно вложение за сообщение.

### Что поддержано

#### Bitrix24 → Telegram

- Single image/file из Bitrix пересылается в Telegram как photo/document.
- Текст Bitrix-сообщения становится caption для photo/document и обрезается под Telegram caption limit.
- Если Bitrix event содержит несколько вложений:
  - если среди них есть image, отправляется первое image-вложение;
  - caption получает suffix вида `📎 ещё 2 вложения`;
  - если image нет, отправляется текстовое сообщение с suffix вида `📎 2 вложения`.
- Для файлов сервис предпочитает имя из `disk.file.get(...).NAME`; если имени нет, подбирает расширение по MIME type или использует fallback на `file_id`.
- Для Bitrix media-message edits сервис старается редактировать caption in-place, а не добавлять новое Telegram media-сообщение.

#### Telegram → Bitrix24

- Single supported attachment из Telegram topic-а пересылается в Bitrix через `im.v2.File.upload`.
- Поддержанные Telegram payload fields: `document`, `photo`, `animation`, `audio`, `video`, `voice`, `video_note`.
- Caption/text Telegram-сообщения передаётся в Bitrix вместе с файлом.
- Для Telegram messages с двумя и более вложениями или с `media_group_id` сервис не делает частичную пересылку: не загружает файлы в Bitrix, не создаёт `message_links` и отвечает служебным сообщением в Telegram topic.

### Рабочие допущения

- Bitrix IM attachment payload может содержать только `data.message.params.FILE_ID` без имени, MIME type и прямого публичного URL.
- `FILE_ID` трактуется как Disk file id; `disk.file.get` может обогатить metadata, а `disk.attachedObject.get` для того же id может возвращать `ERROR_NOT_FOUND`.
- `downloadUrl` от `im.v2.File.download` считается временным URL. Его нельзя сохранять как durable state.
- Telegram Bot API иногда не может скачать Bitrix `downloadUrl` напрямую (`failed to get HTTP URL content`), поэтому нужен server-side download + multipart fallback.
- Текущая модель `message_links` остаётся 1:1: один Bitrix message id ↔ один Telegram message id. Multi-file forwarding поэтому intentionally lossy: Telegram получает первое image или paperclip-summary, а не полноценный альбом/набор документов.

### Ограничения вложений

- Telegram → Bitrix пересылает только один поддержанный файл/media attachment за сообщение; multi-attachment/media-group payloads отклоняются служебным сообщением.
- Telegram stickers/reactions пока не синхронизируются в Bitrix.
- Bitrix multi-file messages не разворачиваются в несколько Telegram messages/media group.
- Bitrix edit, который добавляет вложения к уже текстовому сообщению, не загружает новые файлы в старое Telegram text message; вместо этого сохраняет текстовый flow и добавляет заметку `📎 1 файл` / `📎 2 файла`.
- Replies/thread semantics для attachments не переносятся.

## Ограничения текущего MVP

- Основной production scope — text bridge плюс ограниченная пересылка вложений по правилам выше.
- Telegram-origin stickers/reactions пока не синхронизируются в Bitrix.
- Bitrix reactions не пересылаются в Telegram.
- Telegram replies/thread semantics пока не переносятся в Bitrix.
- Исторические сообщения Bitrix24 не импортируются.
- Поддерживается один Bitrix24 portal и одна Telegram forum group.
- Telegram Bot API не присылает ordinary deleted-message updates для обычных групп/topic-ов, поэтому Telegram → Bitrix delete невозможен через обычное удаление сообщения в Telegram. Поддержанный UX — edit marker `[del]`.
- Бот не может редактировать пользовательские Telegram-сообщения в обычной группе/topic-е, поэтому он не может сам визуально пометить пользовательское сообщение удалённым.
- Групповые Bitrix-чаты реализованы по общим правилам форматирования, но требуют отдельного ручного smoke-test-а на живых данных.

## Архитектура

```text
Bitrix24 user REST webhook
  │
  │  im.v2.Event.subscribe / im.v2.Event.get polling
  ▼
FastAPI service
  ├─ Bitrix polling worker
  ├─ Telegram webhook endpoint
  ├─ Bitrix→Telegram forwarder
  ├─ Telegram→Bitrix event processor
  ├─ Bitrix REST client
  ├─ Telegram Bot API client
  └─ PostgreSQL
       ├─ chat_mappings
       ├─ message_links
       ├─ incoming_events
       └─ polling_offsets
  │
  │  Telegram Bot API
  ▼
Telegram forum group
  └─ topics = mirrored Bitrix24 chats
```

## Технологический стек

- Python 3.12+
- FastAPI — health/readiness и Telegram webhook
- aiogram 3.x — Telegram Bot API client
- PostgreSQL — durable state, mappings, links, idempotency, offsets
- SQLAlchemy 2.x — database models/session
- Docker / Docker Compose — server runtime
- GitHub Actions — CI/deploy to self-hosted runner
- pytest + ruff — tests/lint

## Структура репозитория

```text
.
├── app/
│   ├── api/
│   │   ├── health.py              # GET /health, GET /ready
│   │   └── telegram_webhooks.py   # POST /webhooks/telegram
│   ├── bitrix/
│   │   └── client.py              # Bitrix24 REST client
│   ├── db/
│   │   ├── models.py              # chat_mappings, message_links, incoming_events, polling_offsets
│   │   └── session.py
│   ├── sync/
│   │   ├── bitrix_events.py       # Bitrix event DTO/parsing
│   │   ├── bitrix_forwarder.py    # Bitrix→Telegram sync
│   │   ├── bitrix_messages.py     # Telegram display formatting
│   │   ├── bitrix_poller.py       # im.v2.Event.get polling
│   │   ├── bitrix_worker.py       # worker lifecycle
│   │   └── telegram_events.py     # Telegram→Bitrix sync
│   └── telegram/
│       └── client.py              # Telegram Bot API wrapper
├── scripts/
│   ├── backup-postgres.sh
│   └── deploy-production.sh
├── tests/
├── docker-compose.yml
├── Dockerfile
├── pyproject.toml
└── README.md
```

## HTTP endpoints

- `GET /health` — liveness: процесс жив.
- `GET /ready` — readiness: проверяет production config и доступность БД.
- `POST /webhooks/telegram` — Telegram Bot API webhook.

Bitrix24 IM-события не приходят в HTTP endpoint сервиса. Они забираются фоновым worker-ом через `im.v2.Event.get`.

## Переменные окружения

Актуальный шаблон лежит в `.env.example`. Production `.env` генерируется deploy script-ом из GitHub Secrets / Variables.

Ключевые переменные сервиса:

- `APP_ENV`, `PORT`
- `DATABASE_URL` или compose-пара `POSTGRES_*`, из которой deploy script собирает `DATABASE_URL`
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_GROUP_ID`
- `TELEGRAM_WEBHOOK_SECRET`
- `BITRIX_REST_BASE_URL`
- `BITRIX_POLL_INTERVAL_SECONDS`
- `BITRIX_SELF_USER_ID`

Правила:

- Реальный `.env` не коммитится.
- Секреты хранятся в GitHub Secrets / GitHub Environments.
- В репозитории допустим только `.env.example` без реальных значений.
- `BITRIX_REST_BASE_URL`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, пароли БД и webhook URLs с токенами нельзя печатать в логах/чатах.
- `TELEGRAM_WEBHOOK_SECRET` должен содержать только символы, разрешённые Telegram `secret_token`: `A-Z`, `a-z`, `0-9`, `_`, `-`.
- `POSTGRES_PASSWORD` для существующего production volume нельзя «ротировать» только изменением GitHub Secret: официальный Postgres image применяет этот env var только при первой инициализации пустого data volume. Для ротации нужен отдельный `ALTER USER ... WITH PASSWORD ...`, затем обновление secret/env.

## Локальный запуск

```bash
cp .env.example .env
# отредактировать .env и заменить секреты/ids

docker compose up -d --build

docker compose logs -f app
curl http://127.0.0.1:8081/health
curl http://127.0.0.1:8081/ready
```

Локальный порт приложения по умолчанию — `8081`, bind на `127.0.0.1`.

## Telegram webhook

Webhook URL задаётся при настройке Telegram `setWebhook`:

```text
https://<public-host>/webhooks/telegram
```

Telegram должен отправлять verification token в header:

```http
X-Telegram-Bot-Api-Secret-Token: <TELEGRAM_WEBHOOK_SECRET>
```

`allowed_updates` должны включать минимум:

```json
["message", "edited_message"]
```

## Docker Compose и PostgreSQL durability

Production compose содержит app container и PostgreSQL container. PostgreSQL хранит operational state bridge-а, поэтому volume нельзя считать disposable.

Стабильный named volume:

```text
bitrix_sync_postgres_data
```

Важно: `POSTGRES_PASSWORD` в `docker-compose.yml` — bootstrap-параметр для пустого volume, а не live-настройка существующей БД. Если GitHub Secret `POSTGRES_PASSWORD` поменялся после первой инициализации `bitrix_sync_postgres_data`, app начнёт использовать новый `DATABASE_URL`, а PostgreSQL всё ещё будет ждать старый пароль. Симптом — `asyncpg.exceptions.InvalidPasswordError` на startup app container. Безопасная ротация делается через SQL `ALTER USER`, без удаления volume.

Безопасные операции:

```bash
docker compose restart
docker compose up -d --build
docker compose up -d --remove-orphans
```

Опасные операции без свежего backup-а:

```bash
docker compose down -v
docker system prune --volumes
docker volume rm bitrix_sync_postgres_data
```

Manual backup на сервере:

```bash
APP_DIR=/opt/bitrix_sync/app BACKUP_DIR=/opt/bitrix_sync/backups \
  bash /opt/bitrix_sync/app/scripts/backup-postgres.sh
```

Restore example:

```bash
gunzip -c /opt/bitrix_sync/backups/bitrix_sync_YYYYMMDD_HHMMSS.sql.gz \
  | docker compose exec -T postgres psql -U bitrix_sync bitrix_sync
```

## GitHub Actions / серверный деплой

На push в `main` GitHub Actions деплоит сервис через self-hosted runner с label `bitrix-sync`.

Production flow:

1. Workflow запускает tests и ruff.
2. Runner доставляет свежую версию в `/opt/bitrix_sync/app`.
3. `scripts/deploy-production.sh` пишет серверный `.env` из GitHub Secrets / Variables.
4. Выполняется `docker compose build app`.
5. Поднимается/проверяется `postgres` до `healthy`.
6. Preflight запускает одноразовый app container и проверяет, что текущий `DATABASE_URL` реально подключается к PostgreSQL (`select 1`).
7. Если preflight успешен, обновляется app container: `docker compose up -d --remove-orphans app`.
8. Проверяется `/ready`.

Если preflight падает на DB credentials, не удаляйте volume. Нужно либо вернуть matching `POSTGRES_PASSWORD` secret, либо выполнить password rotation в PostgreSQL через `ALTER USER` и затем повторить deploy.

Production config:

- GitHub Secrets:
  - `POSTGRES_PASSWORD`
  - `TELEGRAM_BOT_TOKEN`
  - `TELEGRAM_GROUP_ID`
  - `TELEGRAM_WEBHOOK_SECRET`
  - `BITRIX_REST_BASE_URL`
- GitHub Variables:
  - `BITRIX_POLL_INTERVAL_SECONDS`
  - `BITRIX_SELF_USER_ID`

## Проверки разработки

```bash
uv run --extra dev python -m pytest -q
uv run --extra dev python -m ruff check .
git diff --check
```

Перед пушем ожидается зелёный статус tests/lint. Remote push делается только по явной команде владельца репозитория.

## Operational notes

- `/ready` должен быть зелёным после деплоя:

```json
{"status":"ok","checks":{"app":"ok","config":{"status":"ok"},"database":{"status":"ok"}}}
```

- Если Telegram webhook persist в БД невозможен, endpoint должен вернуть `503`, чтобы Telegram retry-нул update.
- Bitrix polling offset нельзя продвигать до durable обработки batch-а.
- Для ручных SQL-запросов колонку `polling_offsets.offset` нужно quoting-ить как `"offset"`.
- Telegram `message is not modified` на edit replay — штатный no-op, не ошибка sync-а.

## Roadmap после production MVP

- Полноценная поддержка multi-attachments/media groups вместо текущей 1:1 модели `message_links` и lossy paperclip-summary.
- Исследовать реальный Bitrix multi-file payload и при необходимости изменить модель хранения под несколько Telegram messages на один Bitrix message.
- Telegram/Bitrix replies/thread semantics.
- Синхронизация stickers/reactions, если появится практическая необходимость.
- Более явные статусы/логи для ignored Telegram edits после `[del]`.
- Регулярные production backups и restore drill.
- Возможный fallback для Bitrix delete, если `im.message.delete` откажет по правам: edit на `[deleted]` вместо hard delete.
