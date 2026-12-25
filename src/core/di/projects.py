from dishka import Provider, Scope, alias, provide

from src.api.acl.service import AclService
from src.api.api_tokens.service import ApiTokenService
from src.api.catalog.service import ProjectCatalogService
from src.api.deployments.service import DeploymentReadService
from src.api.environments.service import EnvironmentService
from src.api.ingest_receipts.service import ReceiptService
from src.api.ingest_tokens.service import IngestTokenService
from src.api.investigation_context.service import InvestigationContextService
from src.api.invitations.service import InvitationService
from src.api.members.service import MemberService
from src.api.monitored_services.service import CatalogConfig, MonitoredServiceService
from src.api.project_config.service import ProjectConfigService
from src.api.project_deletion.service import ProjectDeletionService
from src.api.projects.service import ProjectService
from src.core.access.service import ProjectAccess
from src.core.catalog_references import CatalogReferences
from src.core.project_deletion import ProjectCleanup
from src.worker.deployments.service import DeploymentService
from src.worker.integrations.health import ServiceHealthService
from src.worker.integrations.topology import TopologyService
from src.worker.token_usage.service import TokenUsageService


class ProjectsProvider(Provider):
    catalog_references = provide(CatalogReferences, scope=Scope.APP)
    project_access = provide(ProjectAccess, scope=Scope.REQUEST)
    acl_service = provide(AclService, scope=Scope.REQUEST)
    catalog_service = provide(ProjectCatalogService, scope=Scope.REQUEST)
    ingest_token_service = provide(IngestTokenService, scope=Scope.REQUEST)
    receipt_service = provide(ReceiptService, scope=Scope.REQUEST)
    investigation_context_service = provide(InvestigationContextService, scope=Scope.REQUEST)
    project_service = provide(ProjectService, scope=Scope.REQUEST)
    project_config_service = provide(ProjectConfigService, scope=Scope.REQUEST)
    catalog_config = alias(source=ProjectConfigService, provides=CatalogConfig)
    project_cleanup = provide(ProjectCleanup, scope=Scope.REQUEST)
    project_deletion_service = provide(ProjectDeletionService, scope=Scope.REQUEST)
    environment_service = provide(EnvironmentService, scope=Scope.REQUEST)
    monitored_service_service = provide(MonitoredServiceService, scope=Scope.REQUEST)
    api_token_service = provide(ApiTokenService, scope=Scope.REQUEST)
    deployment_read_service = provide(DeploymentReadService, scope=Scope.REQUEST)
    member_service = provide(MemberService, scope=Scope.REQUEST)
    invitation_service = provide(InvitationService, scope=Scope.REQUEST)
    token_usage_service = provide(TokenUsageService, scope=Scope.REQUEST)
    deployment_service = provide(DeploymentService, scope=Scope.REQUEST)
    topology_service = provide(TopologyService, scope=Scope.REQUEST)
    service_health_service = provide(ServiceHealthService, scope=Scope.REQUEST)
