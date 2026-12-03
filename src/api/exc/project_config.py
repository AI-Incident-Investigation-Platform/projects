from src.core.errors import NotFoundError, RuleViolationError


class ProjectConfigNotFoundError(NotFoundError):
    code = "project.config_version_not_found"
    message = "Версия настроек проекта не найдена"


class AlertRuleNotFoundError(NotFoundError):
    code = "alert_rule.not_found"
    message = "Правило алерта не найдено"


class RuleEnvironmentInvalidError(RuleViolationError):
    code = "alert_rule.environment_invalid"
    message = "Окружение правила не относится к проекту"
