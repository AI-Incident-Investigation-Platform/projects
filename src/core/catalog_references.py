from uuid import UUID

import httpx
from pydantic import BaseModel, StrictBool

from src.core.config import cfg
from src.core.errors import IntegrationUnavailableError
from src.core.security.dto import CurrentUser


class ReferencesUnavailableError(IntegrationUnavailableError):
    code = "catalog.references_unavailable"
    message = "Не удалось проверить связи каталога"


class _Check(BaseModel):
    referenced: StrictBool


class CatalogReferences:
    """Проверка внешних ссылок до блокировки каталога, с правами текущего участника."""

    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def _check(
        self, user: CurrentUser, url: str, project: UUID, kind: str, target: UUID
    ) -> bool:
        try:
            response = await self._http.post(
                f"{url.rstrip('/')}/internal/v1/projects/{project}/catalog/check-references",
                headers={"Authorization": f"Bearer {user.access_token}"},
                json={"kind": kind, "id": str(target)},
                timeout=cfg.references.timeout_seconds,
                follow_redirects=False,
            )
            if response.status_code != 200:
                raise ReferencesUnavailableError()
            return _Check.model_validate_json(response.content).referenced
        except (httpx.HTTPError, ValueError) as exc:
            raise ReferencesUnavailableError() from exc

    async def has_connector(self, user: CurrentUser, project: UUID, environment: UUID) -> bool:
        return await self._check(
            user, cfg.references.integrations_url, project, "environment", environment
        )

    async def has_links(self, user: CurrentUser, project: UUID, service: UUID) -> bool:
        for url in (cfg.references.integrations_url, cfg.references.content_url):
            if await self._check(user, url, project, "service", service):
                return True
        return False
