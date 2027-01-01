from aiip_kit.catalog_guards import catalog_guard_table
from aiip_kit.outbox.tables import inbox_table, outbox_table

from src.core.db.models.api_token import ApiToken
from src.core.db.models.avatar import Avatar, AvatarScan
from src.core.db.models.base import Base
from src.core.db.models.deployment import Deployment
from src.core.db.models.deployment_receipt import DeploymentReceipt
from src.core.db.models.environment import Environment
from src.core.db.models.invitation import Invitation
from src.core.db.models.membership import Membership
from src.core.db.models.monitored_service import MonitoredService
from src.core.db.models.observed_edge import ObservedEdge
from src.core.db.models.project import Project
from src.core.db.models.project_config_snapshot import ProjectConfigSnapshot
from src.core.db.models.project_deletion import ProjectDeletion
from src.core.db.models.role import Role
from src.core.db.models.service_dependency import ServiceDependency
from src.core.db.models.service_health import ServiceHealth

catalog_guards = catalog_guard_table(Base.metadata)
inbox = inbox_table(Base.metadata)
outbox = outbox_table(Base.metadata)

__all__ = [
    "ApiToken",
    "Avatar",
    "AvatarScan",
    "Base",
    "Deployment",
    "DeploymentReceipt",
    "Environment",
    "Invitation",
    "Membership",
    "MonitoredService",
    "ObservedEdge",
    "Project",
    "ProjectConfigSnapshot",
    "ProjectDeletion",
    "Role",
    "ServiceDependency",
    "ServiceHealth",
    "catalog_guards",
    "inbox",
    "outbox",
]
