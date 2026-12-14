# projects и требования продукта

Сверка с документацией продукта
([AI-Incident-Investigation-Platform/docs](https://github.com/AI-Incident-Investigation-Platform/docs)),
редакция baseline v3 с машинными контрактами в `contracts/`.

Статусы: **есть** — реализовано; **частично**; **нет** — не начато;
**расходится** — сделано иначе, причина рядом.

## Проекты, окружения, сервисы — 05 §3, §10 B-02, `main-public.openapi.yaml`

Снимок получателей для `notifications` (раздел 12) — **есть**.
Списки с `page` и `per_page` описаны в публичном OpenAPI.

| Требование | Статус | Комментарий |
|---|---|---|
| Проекты: список своих, создание, чтение, изменение | есть | |
| `slug` проекта уникален | есть | |
| Архивация проекта (`archived_at`) | не будет | решение пользователя: архивации нет, проект удаляется целиком (см. backend/README.md, раздел «Удаление») |
| Окружения: список, создание, изменение; `slug` уникален в проекте | есть | |
| Сервисы: список с фильтром по окружению, создание, чтение, изменение; имя уникально в окружении | есть | |
| Окружение сервиса — из того же проекта | есть | составной внешний ключ и `422` |
| `GET /services/{id}/health` | частично | отдаёт последнее наблюдение из `service_health`; без свежих данных — `unknown`. Пишется консьюмером `service.health_changed`; эмиттер в `integrations` ещё не реализован |
| `GET /projects/{id}/topology` | есть | настроенные и наблюдаемые рёбра, здоровье сервисов; `topology.observed` принимается консьюмером |
| Связи сервисов | есть | `GET/PUT/DELETE /services/{id}/dependencies[/{to_id}]`, `catalog.changed` |
| Каталог для `integrations` и MCP | есть | `GET /internal/v1/projects/{id}/catalog` со scope `projects.catalog.read` |
| Правила алертов, бюджеты, снимки конфигурации | есть | `alert_rules`, `budgets`, `config_snapshots`, `config.changed`, internal `GET /projects/{id}/config?version=` |
| Реестр выкаток | есть | принимает `deployment.received`, сохраняет выкатки; читаются через `GET /projects/{id}/deployments`, `GET /services/{id}/deployments`, `GET /deployments/{id}` и отдаются во внутренний контур `incidents` и MCP (с `commit_sha`). Квитанция приёма хранится (`deployment_receipts`, `stored`/`duplicate`/`rejected`) и отдаётся `ingest` внутренним read-эндпоинтом для публичного `GET /api/v1/ingest/receipts/{receipt_id}` |
| Списки постранично | есть | у списков `page`/`per_page` в запросе, `total`/`pages` в ответе |

## Доступ — `contracts/AUTH_BOUNDARY.md`, 05 §9, 02

| Требование | Статус | Комментарий |
|---|---|---|
| Токен проверяется сервисом по JWKS: подпись, `alg`, `iss`, `aud`, срок | есть | |
| Отзыв сессии — по пропуску в Dragonfly, кэш недоступен — отказ | есть | |
| CSRF — `Origin` у изменяющих запросов | есть | |
| Создатель проекта — owner; глобальных ролей нет | есть | |
| Не участник — `404`, участник без права — `403` | есть | |
| Встроенные роли и права | есть | см. [design.md](design.md#роли-и-права) |
| Участники: список, смена роли, исключение, выход; роли — список | есть | правила назначения — [design.md](design.md#роли-и-права) |
| Приглашение участника | расходится | зовут зарегистрированного пользователя по `user_id` (найден в `users`), а не любой email; он принимает сам. Решение пользователя 2026-10-30, контракт обновлён |
| Права для других сервисов в Dragonfly | есть | `GET /internal/v1/acl` со служебным токеном `auth`, запись после commit, см. [design.md](design.md#права-для-других-сервисов) |
| API-токены проекта (`X-Ingest-Key`): выпуск с показом один раз, хранение хэша, привязка к окружению, отзыв | есть | проверку при приёме делает `ingest` по `projects:token:<sha256>` и `GET /internal/v1/api-tokens/{sha256}`; `last_used_at` — по команде `token.used`, см. [design.md](design.md#api-токены-проекта) |
| Аудит изменений ролей и участников | нет | |
| События для `notifications` (`backend/messaging.md`) | есть | изменения проекта и членства, создание приглашений и письмо приглашения через outbox |

## Телеметрия — 08 §3

| Требование | Статус | Комментарий |
|---|---|---|
| JSON-логи: `timestamp`, `level`, `event`, `trace_id`, `service_name` | есть | плюс `service_version`; `request_id` совпадает с `trace_id` |
| OTEL-ресурс `service.name`, `service.version` | есть | `deployment.environment` не пишется: окружение одно |
| W3C trace context, OTLP в Alloy; спаны Postgres, Dragonfly, httpx | есть | |
| `/metrics`, liveness и readiness | есть | |
