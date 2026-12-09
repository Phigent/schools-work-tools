class AppError(Exception):
    status = 400
    code = "APP_ERROR"

    def __init__(self, message: str, code: str | None = None, status: int | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if status:
            self.status = status

    def as_dict(self) -> dict:
        return {"ok": False, "error": {"code": self.code, "message": self.message}}


class ValidationError(AppError):
    status = 400
    code = "VALIDATION_ERROR"


class NotFoundError(AppError):
    status = 404
    code = "NOT_FOUND"


class ForbiddenError(AppError):
    status = 403
    code = "FORBIDDEN"


class ConflictError(AppError):
    status = 409
    code = "CONFLICT"


class PipelineError(AppError):
    status = 422
    code = "PIPELINE_ERROR"
