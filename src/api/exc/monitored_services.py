from src.core.errors import ConflictError, NotFoundError, RuleViolationError


class ServiceNotFoundError(NotFoundError):
    code = "service.not_found"
    message = "Сервис не найден"


class ServiceNameTakenError(ConflictError):
    code = "service.name_taken"
    message = "Сервис с таким именем в окружении уже есть"


class ServiceEnvironmentInvalidError(RuleViolationError):
    code = "service.environment_invalid"
    message = "Окружение не найдено в этом проекте"


class DependencyInvalidError(RuleViolationError):
    code = "service.dependency_invalid"
    message = "Связь должна соединять два разных сервиса одного проекта"


class ServiceHasDeploymentsError(ConflictError):
    code = "service.has_deployments"
    message = "Нельзя удалить или перенести сервис с историей выкаток"


class ServiceHasLinksError(ConflictError):
    code = "service.has_links"
    message = "Сначала отвяжите сервис от репозиториев и документов"
