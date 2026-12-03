from src.core.errors import RuleViolationError


class ProjectSlugConfirmationError(RuleViolationError):
    code = "project.confirm_slug_mismatch"
    message = "Для удаления укажите текущий slug проекта"
