from src.core.errors import RuleViolationError


class InvalidContextWindowError(RuleViolationError):
    code = "project.context_window_invalid"
    message = "Начало окна должно быть не позже окончания"
