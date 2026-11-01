"""统一错误体系：业务码 + HTTP 状态 + 可给前端/Agent 的修复提示。"""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    """所有可预期业务异常的基类。

    code 稳定不变，供前端与 MCP Agent 分支判断；
    detail 给人/Agent 看，hint 是可执行的修复建议。
    """

    code: str = "app_error"
    http_status: int = 400

    def __init__(
        self,
        message: str,
        *,
        detail: Any = None,
        hint: str | None = None,
        code: str | None = None,
        http_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.hint = hint
        if code:
            self.code = code
        if http_status:
            self.http_status = http_status

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.detail is not None:
            payload["detail"] = self.detail
        if self.hint:
            payload["hint"] = self.hint
        return payload


class ValidationError(AppError):
    code = "validation_error"
    http_status = 422


class Unauthorized(AppError):
    code = "unauthorized"
    http_status = 401


class Forbidden(AppError):
    code = "forbidden"
    http_status = 403


class NotFound(AppError):
    code = "not_found"
    http_status = 404


class Conflict(AppError):
    code = "conflict"
    http_status = 409


class RateLimited(AppError):
    code = "rate_limited"
    http_status = 429


class ProviderError(AppError):
    """上游供应商错误。status 保留原始状态码便于排查。"""

    code = "provider_error"
    http_status = 502

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        upstream_status: int | None = None,
        upstream_body: Any = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(message, **kwargs)
        self.provider = provider
        self.upstream_status = upstream_status
        self.upstream_body = upstream_body

    def to_payload(self) -> dict[str, Any]:
        payload = super().to_payload()
        payload["provider"] = self.provider
        if self.upstream_status is not None:
            payload["upstream_status"] = self.upstream_status
        return payload
