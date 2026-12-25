from fastapi import APIRouter

from src.api.acl.v1.router import router as acl_v1_router
from src.api.api_tokens.v1.router import router as api_tokens_v1_router
from src.api.catalog.v1.router import router as catalog_v1_router
from src.api.deployments.v1.router import router as deployments_v1_router
from src.api.environments.v1.router import router as environments_v1_router
from src.api.ingest_receipts.v1.router import router as ingest_receipts_v1_router
from src.api.ingest_tokens.v1.router import router as ingest_tokens_v1_router
from src.api.investigation_context.v1.router import router as investigation_context_v1_router
from src.api.invitations.v1.router import router as invitations_v1_router
from src.api.members.v1.router import router as members_v1_router
from src.api.monitored_services.v1.router import internal_router as internal_services_v1_router
from src.api.monitored_services.v1.router import router as services_v1_router
from src.api.project_config.v1.router import internal_router as internal_config_v1_router
from src.api.project_config.v1.router import router as config_v1_router
from src.api.project_deletion.v1.router import router as deletion_v1_router
from src.api.projects.v1.router import router as projects_v1_router

v1_router = APIRouter(prefix="/v1")
v1_router.include_router(projects_v1_router)
v1_router.include_router(config_v1_router)
v1_router.include_router(deletion_v1_router)
v1_router.include_router(environments_v1_router)
v1_router.include_router(services_v1_router)
v1_router.include_router(api_tokens_v1_router)
v1_router.include_router(deployments_v1_router)
v1_router.include_router(members_v1_router)
v1_router.include_router(invitations_v1_router)

router = APIRouter(prefix="/api")
router.include_router(v1_router)

# служебный API для других сервисов: не опубликован через Traefik, только внутри кластера
internal_v1_router = APIRouter(prefix="/v1")
internal_v1_router.include_router(acl_v1_router)
internal_v1_router.include_router(catalog_v1_router)
internal_v1_router.include_router(ingest_receipts_v1_router)
internal_v1_router.include_router(ingest_tokens_v1_router)
internal_v1_router.include_router(investigation_context_v1_router)
internal_v1_router.include_router(internal_config_v1_router)
internal_v1_router.include_router(internal_services_v1_router)

internal_router = APIRouter(prefix="/internal")
internal_router.include_router(internal_v1_router)
