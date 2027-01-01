from src.core.errors import ConflictError, RuleViolationError


class AvatarTooLargeError(RuleViolationError):
    code = "request.invalid"
    message = "Превышен допустимый размер аватара"


class ProjectSlugTakenError(ConflictError):
    code = "project.slug_taken"
    message = "Проект с таким slug уже есть"
