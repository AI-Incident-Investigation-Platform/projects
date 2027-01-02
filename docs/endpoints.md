# Эндпоинты projects

Снаружи — через Traefik: `http://localhost/api/v1/...`. Внутри кластера —
`http://projects:8003/api/v1/...`. Служебные роуты (`/health`, `/ready`,
`/metrics`, `/internal/v1/...`) живут вне `/api` и через gateway не
pубликуются. Контракт —
`contracts/openapi/main-public.openapi.yaml` и `contracts/AUTH_BOUNDARY.md`
в репозитории `docs`.

Gateway ограничивает сервис: 200 запросов/с на IP, burst 400.
Сверх бюджета пользователя или сервиса — `429 rate_limited` с `Retry-After`
в секундах, при отказе лимитера — `503 dependency_unavailable`. Сверх предела
одновременных запросов пода (`service.max_concurrent_requests`, 64) сервис
отвечает `503` с `Retry-After`.

## Авторизация

Каждый роут `/api` требует access-токен `auth`: кука `access_token` из
браузера или `Authorization: Bearer` от другого сервиса. Изменяющий запрос
с куки принимается только с `Origin` из `auth.allowed_origins`.

Право — из роли пользователя в проекте. Не участник получает `404` того
объекта, к которому обратился (проект, окружение, сервис): чужой объект не
отличить от несуществующего. Участник без нужного права — `403`.

## Публичные

| Метод и путь | Право | Вход | Ответ |
|---|---|---|---|
| `GET /api/v1/projects` | участник | `page`, `per_page` (1–200, 50) | `200` `{items: [Project], page, per_page, total, pages}` — проекты, где пользователь участник |
| `POST /api/v1/projects` | любой вошедший | `{name, slug, description?}` | `201` `Project`; создатель — owner |
| `GET /api/v1/projects/{project_id}` | `project.read` | — | `200` `Project` |
| `PATCH /api/v1/projects/{project_id}` | `project.manage` | `{name?, slug?, description?}` | `200` `Project` |
| `PUT /api/v1/projects/{project_id}/avatar` | `project.manage` | обязательный query `body`, тип хранения `image/png` | `204`; старая картинка удаляется |
| `DELETE /api/v1/projects/{project_id}/avatar` | `project.manage` | — | `204` |
| `GET /api/v1/projects/{project_id}/avatar` | участник или адресат действующего приглашения | прежний GET, `v` — UUID версии | `200` изображение; нет сессии — `401`; нет доступа, текущей версии или активного проекта — `404` |
| `GET /api/v1/projects/{project_id}/environments` | `project.read` | `page`, `per_page` | `200` `{items: [Environment], page, per_page, total, pages}` |
| `POST /api/v1/projects/{project_id}/environments` | `project.manage` | `{name, slug, is_production?}` | `201` `Environment` |
| `PATCH /api/v1/environments/{environment_id}` | `project.manage` | `{name?, slug?, is_production?}` | `200` `Environment` |
| `DELETE /api/v1/environments/{environment_id}` | `project.manage` | — | `204`, удаляет и токены окружения; `409` при наличии сервисов, правил алертов или интеграций (`environment.has_integrations`); `503 catalog.references_unavailable`, если проверка связей недоступна |
| `GET /api/v1/projects/{project_id}/services` | `project.read` | `environment_id?`, `page`, `per_page` | `200` `{items: [Service], page, per_page, total, pages}` |
| `POST /api/v1/projects/{project_id}/services` | `project.manage` | `ServiceWrite` | `201` `Service` |
| `GET /api/v1/services/{service_id}` | `project.read` | — | `200` `Service` |
| `PATCH /api/v1/services/{service_id}` | `project.manage` | поля `ServiceWrite`, все необязательны | `200` `Service`; `409` при смене окружения с историей выкаток |
| `DELETE /api/v1/services/{service_id}` | `project.manage` | — | `204`; `409` при наличии выкаток или ссылок из репозиториев и документов (`service.has_links`); `503 catalog.references_unavailable`, если проверка связей недоступна |
| `GET /api/v1/services/{service_id}/dependencies` | `project.read` | — | `200` `{items: [Dependency]}` |
| `PUT /api/v1/services/{service_id}/dependencies/{to_service_id}` | `project.manage` | `{kind?}` | `204`; связать можно только два сервиса одного проекта |
| `DELETE /api/v1/services/{service_id}/dependencies/{to_service_id}` | `project.manage` | — | `204` |
| `GET /api/v1/services/{service_id}/health` | `project.read` | — | `200` `ServiceHealth`; пишется из `service.health_changed`, без свежих наблюдений — `unknown` |
| `GET /api/v1/projects/{project_id}/topology` | `project.read` | `environment_id` | `200` `Topology`: первые 1000 сервисов по ID, без актуального наблюдения — `unknown` |
| `GET /api/v1/projects/{project_id}/deployments` | `project.read` | `environment_id?`, `service_id?`, `page`, `per_page` | `200` `{items: [Deployment], page, per_page, total, pages}`, по времени выкатки, свежие сверху |
| `GET /api/v1/services/{service_id}/deployments` | `project.read` | `page`, `per_page` | `200` `{items: [Deployment], page, per_page, total, pages}` |
| `GET /api/v1/deployments/{deployment_id}` | `project.read` | — | `200` `Deployment`; нет доступа или нет выкатки — `404` |
| `GET /api/v1/projects/{project_id}/api-tokens` | `api_token.manage` | `page`, `per_page` | `200` `{items: [ApiToken], page, per_page, total, pages}`, отозванные тоже |
| `POST /api/v1/projects/{project_id}/api-tokens` | `api_token.manage` | `{name, environment_id, scopes?, expires_at?}` | `201` `{token: ApiToken, secret}`, `Cache-Control: no-store`; отсутствующее или чужое окружение — `422` |
| `DELETE /api/v1/projects/{project_id}/api-tokens/{token_id}` | `api_token.manage` | — | `204`; повторный отзыв — тоже `204` |
| `GET /api/v1/projects/{project_id}/members` | `project.read` | — | `200` `{items: [Member]}` |
| `PATCH /api/v1/projects/{project_id}/members/{user_id}` | `member.manage` | `{role}` | `200` `Member` |
| `DELETE /api/v1/projects/{project_id}/members/{user_id}` | `member.manage`; свой id — любой участник | — | `204`; свой id — выход из проекта |
| `GET /api/v1/projects/{project_id}/roles` | `project.read` | — | `200` `{items: [Role]}`, от широкой роли к узкой |
| `GET /api/v1/projects/{project_id}/my-permissions` | `project.read` | — | `200` `{role, permissions, acl_version}` |
| `POST /api/v1/projects/{project_id}/transfer` | `ownership.manage` | `{new_owner_user_id}` | `204`; бывший owner — admin |
| `GET /api/v1/projects/{project_id}/invitations` | `member.manage` | — | `200` `{items: [Invitation]}` — ждущие |
| `POST /api/v1/projects/{project_id}/invitations` | `member.manage` | `{user_id, role}` | `201` `Invitation`; задача письма записана в outbox вместе с приглашением, доставка асинхронная |
| `DELETE /api/v1/projects/{project_id}/invitations/{invitation_id}` | `member.manage` | — | `204`; приглашение с ответом не меняется |
| `GET /api/v1/invitations` | вошедший | — | `200` `{items: [Invitation]}` — ждущие приглашения ему |
| `POST /api/v1/invitations/{invitation_id}/accept` | приглашённый | — | `200` `Invitation`; повтор — тот же ответ |
| `POST /api/v1/invitations/{invitation_id}/decline` | приглашённый | — | `204`; повтор — тоже `204` |

- `Project` — `{id, name, slug, description, created_at, avatar_id, avatar_url}`.
  `avatar_url` — подписанный GET S3 на 300 секунд или `null`.
- `Environment` — `{id, project_id, name, slug, is_production}`.
- `Service` — `{id, project_id, environment_id, name, external_names,
  description, repository_url, health_url, created_at}`.
- `ServiceWrite` — `{environment_id, name, external_names?, description?,
  repository_url?, health_url?}`; URL — `http(s)://`, до 2048 символов.
- `ApiToken` — `{id, project_id, environment_id, name, prefix, scopes,
  created_by, created_at, expires_at, last_used_at, revoked_at}`. Секрета в
  нём нет: `secret` (`aiip_` + 43 символа) приходит один раз в ответе
  `POST`, внешний мониторинг шлёт его в `X-Ingest-Key`. `scopes` —
  `alert.ingest`, `deployment.ingest`, по умолчанию оба. `last_used_at`
  заполнит приём алертов.
- `Role` — `{key, name, permissions}`; `Member` — `{user_id, role,
  joined_at}`. Имя и почту участника фронтенд берёт пачкой из `users`
  (`GET /api/v1/users/lookup`).
- `Invitation` — `{id, project: {id, name, slug, avatar_url}, user_id, role: {key,
  name}, invited_by, status, created_at, expires_at, responded_at}`;
  `status` — `pending`, `accepted`, `declined`, `revoked`, `expired`.
  Ссылка на картинку выдаётся только во входящих адресата, в остальных ответах `null`.
  Приглашение живёт `invitations.ttl_days` (7) дней.
- Роль назначают и снимают в пределах своих прав: права роли участника и
  новой роли должны быть у назначающего. Свою роль не меняют; последнего
  owner'а (`ownership.manage`) не снимают и не исключают.
- Приглашают зарегистрированного пользователя по `user_id`: `projects`
  проверяет его в `users` (`GET /api/v1/users/lookup` с токеном
  приглашающего) и берёт оттуда почту для письма. Письмо не поставилось —
  приглашение всё равно создано. Принявший становится участником с ролью
  приглашения; уже участник остаётся со своей ролью.
- `slug` — строчные латинские буквы, цифры и `-`, с буквы или цифры.
  `slug` проекта уникален глобально, окружения — в проекте; имя сервиса
  уникально в окружении.
- `PATCH` меняет только присланные поля, остальные остаются прежними.
  `null` очищает `repository_url` и `health_url` сервиса; у остальных
  полей `null` — `422`.
- Списки — постранично, как в filmvault: `page`/`per_page` в запросе,
  `page`, `per_page`, `total`, `pages` в ответе. Страница за пределами —
  пустой `items` при верном `total`. Порядок — время создания.

## Служебные

| Метод и путь | Кто зовёт | Ответ |
|---|---|---|
| `GET /health` | kubelet: liveness, startup | `200 {status: "ok"}`, зависимостей не проверяет |
| `POST /internal/v1/projects/{project_id}/catalog/validate` | `content`, `integrations`: пользовательский Bearer, `project.read` | `{kind: "service" или "environment", ids: 1–100 UUID}`. Меняет версии целей, `204` после commit, `404` при отсутствии хотя бы одной цели в проекте, `401/403` при отказе доступа, `422` при неверном теле |
| `GET /ready` | kubelet: readiness | `200`, если доступны Postgres и Dragonfly; иначе `503` |
| `GET /metrics` | Alloy | метрики Prometheus |
| `GET /internal/v1/api-tokens/{sha256}` | `ingest` при промахе токена в Dragonfly (`aiip-kit`, `DragonflyApiTokenReader`) | `200` — снимок токена по `backend/decisions.md`, пункт 2, `Cache-Control: no-store`, заодно в Dragonfly; неизвестный digest — `404 api_token.unknown` и отрицательная запись на секунду. Scope `projects.tokens.read` |
| `GET /internal/v1/acl/recipients?project_id={uuid}` | Только `notifications`, scope `projects.acl.read` | `200` `{acl_version, user_ids}`, `no-store`; отсутствующий или удаляемый проект — `0, []`. Без служебного JWT — `401`, другой сервис или scope — `403` |
| `GET /internal/v1/projects/{project_id}/catalog` | `integrations`, MCP (`aiip-kit`) | `200` — сервисы проекта с `external_names` и связями; `Cache-Control: no-store`. Scope `projects.catalog.read` |
| `GET /internal/v1/projects/{project_id}/health-counts` | `incidents` от имени пользователя, `project.read` | Необязательный `environment_id`. `200 {healthy_services, total_services}`, `no-store`. Все сервисы в выборке, здоровы только с актуальным `healthy`. Нет сессии — `401`, нет права — `403`, проект недоступен — `404`, неверный UUID — `422`, сбой зависимости — `503` |
| `GET /internal/v1/projects/{project_id}/investigation-context` | `incidents`, MCP (`aiip-kit`) | `200` — сервисы и выкатки за окно времени (`from`/`to`, `service_id` повторяется), выкатки с `commit_sha` и без `source_url`; `Cache-Control: no-store`. Scope `projects.config.read` |
| `GET /internal/v1/ingest/receipts/{receipt_id}` | `incidents` — публичный путь квитанций `/api/v1/ingest/receipts/{id}` | `200` `{receipt_id, project_id, status: "stored"|"duplicate"|"rejected", created_at}`; неизвестная — `404 receipt.not_found`. Scope `projects.receipts.read` |
| `GET /internal/v1/acl?project_id=&user_id=` | любой сервис при промахе прав в Dragonfly (`aiip-kit`, `HttpAclSource`) | `200` — снимок прав по `backend/decisions.md`, пункт 1, `Cache-Control: no-store`; заодно кладёт его в Dragonfly. Не участник — `member` и `role` равны `null`, неизвестный проект — `project_state: "missing"` |

Для `health-counts` используется пользовательская сессия: `incidents`
передаёт access-токен в `Authorization: Bearer`. Остальной `/internal`
требует служебный токен `auth` (`Authorization: Bearer`,
`token_use=service`) с `aud` `projects` и scope эндпоинта;
пользовательский токен сюда не подходит — `401`.

## Ошибки

Тело — конверт `error` из контракта: `{"error": {code, message,
request_id, details?}}`; `request_id` — `trace_id` запроса, он же в
заголовке `X-Request-ID`.

| Код | Статус | Когда |
|---|---|---|
| `security.not_authenticated` | 401 | токена нет, подпись, срок, `iss` или `aud` неверны, пропуска сессии нет |
| `security.origin_forbidden` | 403 | изменяющий запрос с куки без разрешённого `Origin` |
| `access.permission_denied` | 403 | участник без права; `details.permission` — какого |
| `api_token.unknown` | 404 | `/internal/v1/api-tokens`: токена с таким digest нет |
| `access.unavailable` | 503 | права не проверить: Dragonfly или БД недоступны |
| `security.scope_denied` | 403 | служебный токен без scope этого `/internal`-эндпоинта |
| `project.not_found` | 404 | проекта нет или пользователь в нём не участник |
| `environment.not_found` | 404 | окружения нет или оно в чужом проекте |
| `service.not_found` | 404 | сервиса нет или он в чужом проекте |
| `api_token.not_found` | 404 | токена нет в этом проекте |
| `project.slug_taken` | 409 | `slug` проекта занят |
| `environment.slug_taken` | 409 | `slug` окружения в проекте занят |
| `environment.has_services` | 409 | в окружении остались сервисы |
| `environment.has_rules` | 409 | правило алертов ссылается на окружение |
| `service.has_deployments` | 409 | сервис с выкатками нельзя удалить или перенести в другое окружение |
| `service.name_taken` | 409 | имя сервиса в окружении занято |
| `service.environment_invalid` | 422 | окружения нет в этом проекте; `details.environment_id` |
| `service.dependency_invalid` | 422 | связь сервиса с самим собой или с сервисом другого проекта |
| `deployment.not_found` | 404 | выкатки нет или пользователь не участник проекта |
| `api_token.environment_invalid` | 422 | окружения нет в этом проекте; `details.environment_id` |
| `api_token.expiry_invalid` | 422 | `expires_at` не в будущем |
| `access.role_not_grantable` | 403 | роль участника или назначаемая роль шире прав назначающего; `details.role` |
| `member.not_found` | 404 | участника нет в проекте |
| `member.own_role` | 422 | попытка сменить свою роль |
| `member.owner_transfer_required` | 422 | попытка назначить роль owner через смену роли; владельца назначают только передачей |
| `member.role_invalid` | 422 | роли с таким ключом нет |
| `member.last_owner` | 422 | снятие или исключение последнего owner'а |
| `invitation.not_found` | 404 | приглашения нет в проекте или оно не текущему пользователю |
| `invitation.gone` | 410 | ответ на отозванное, отклонённое, истёкшее или принятое (для decline) приглашение |
| `invitation.already_pending` | 409 | пользователь уже приглашён и не ответил |
| `invitation.already_member` | 409 | пользователь уже участник |
| `invitation.user_invalid` | 422 | пользователя нет в `users`; `details.user_id` |
| `invitation.role_invalid` | 422 | роли с таким ключом нет |
| `invitation.owner_transfer_required` | 422 | попытка пригласить с ролью owner; владельца назначают только передачей |
| `users.unavailable`, `users.bad_response` | 503, 502 | `users` недоступен или ответил не по контракту; приглашение не создано |
| `request.invalid` | 422 | тело или параметры не прошли валидацию, поля — в `details.errors` |
| `auth.unavailable`, `auth.bad_response` | 503, 502 | ключ токена неизвестен, а JWKS `auth` не получить |
| `db.unavailable`, `cache.unavailable` | 503 | Postgres или Dragonfly недоступны |
| `service.overloaded` | 503 | под перегружен; заголовок `Retry-After` |
| `internal_error` | 500 | всё непредусмотренное; подробности только в логе |
### Проверка сервисов алерта

`POST /internal/v1/projects/{project_id}/alert-services` — incidents,
JWT `projects.config.read` (401/403). `environment_id`, массив `service_ids`,
необязательное `external_name`. Только чтение: возвращает `null` для чужого
или удалённого окружения, иначе совпавшие сервисы. По имени возвращает
не более двух записей, чтобы вызывающий отличал неоднозначное совпадение.
