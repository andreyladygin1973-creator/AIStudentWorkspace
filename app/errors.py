class AppError(Exception):
    """Ошибка, которую можно безопасно показать пользователю."""

    def __init__(self, status, message, code="error", extra=None):
        super().__init__(message)
        self.status = int(status)
        self.message = str(message)
        self.code = code
        self.extra = extra or {}

    def to_dict(self):
        data = {"message": self.message, "code": self.code}
        data.update(self.extra)
        return data
