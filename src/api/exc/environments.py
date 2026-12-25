from src.core.errors import ConflictError, NotFoundError


class EnvironmentNotFoundError(NotFoundError):
    code = "environment.not_found"
    message = "Окружение не найдено"


class EnvironmentSlugTakenError(ConflictError):
    code = "environment.slug_taken"
    message = "Окружение с таким slug в проекте уже есть"


class EnvironmentHasServicesError(ConflictError):
    code = "environment.has_services"
    message = "В окружении есть сервисы, сначала удалите их"


class EnvironmentHasRulesError(ConflictError):
    code = "environment.has_rules"
    message = "Сначала удалите или перенесите правила алертов окружения"


class EnvironmentHasIntegrationsError(ConflictError):
    code = "environment.has_integrations"
    message = "Сначала удалите интеграции окружения"
