from collections.abc import AsyncIterator

from aiip_kit.access.checker import AccessChecker, DragonflyAccessChecker
from aiip_kit.service_auth.verifier import JwtServiceTokenVerifier, ServiceTokenVerifier
from dishka import Provider, Scope, provide
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.access.acl import AclStore
from src.core.api_tokens.cache import ApiTokenCache
from src.core.config import cfg
from src.core.db.uow import CacheUnitOfWork, UnitOfWork
from src.core.security.signing_keys import SigningKeys


class AccessProvider(Provider):
    acl_store = provide(AclStore, scope=Scope.APP)
    api_token_cache = provide(ApiTokenCache, scope=Scope.REQUEST)

    @provide(scope=Scope.REQUEST)
    async def get_cache_uow(
        self, session_factory: async_sessionmaker
    ) -> AsyncIterator[CacheUnitOfWork]:
        # Снимки для Dragonfly читают только закоммиченные данные.
        async with session_factory() as session:
            yield CacheUnitOfWork(UnitOfWork(session))

    @provide(scope=Scope.APP)
    def get_access_checker(self, redis: Redis, acl: AclStore) -> AccessChecker:
        # Общий checker объединяет одновременные промахи. Сессия БД только на чтение снимка.
        return DragonflyAccessChecker(redis, acl, session_prefix=cfg.auth.session_key_prefix)

    @provide(scope=Scope.APP)
    def get_service_token_verifier(
        self, signing_keys: SigningKeys, redis: Redis
    ) -> ServiceTokenVerifier:
        # служебный токен auth подписан тем же ключом, что и пользовательский: JWKS общий
        return JwtServiceTokenVerifier(
            signing_keys, audience=cfg.service.name, issuer=cfg.auth.issuer, redis=redis
        )
