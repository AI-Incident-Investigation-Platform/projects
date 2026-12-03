from src.core.errors import NotFoundError


class DeploymentNotFoundError(NotFoundError):
    code = "deployment.not_found"
    message = "Выкатка не найдена"
