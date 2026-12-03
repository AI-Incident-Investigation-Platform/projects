from src.core.errors import NotFoundError


class ReceiptNotFoundError(NotFoundError):
    code = "receipt.not_found"
    message = "Квитанция не найдена"
