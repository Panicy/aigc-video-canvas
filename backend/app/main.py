"""应用入口：生命周期、中间件、异常、路由。"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1 import agent as agent_routes
from app.api.v1 import assets as asset_routes
from app.api.v1 import auth as auth_routes
from app.api.v1 import billing as billing_routes
from app.api.v1 import canvas as canvas_routes
from app.api.v1 import director as director_routes
from app.api.v1 import generations as generation_routes
from app.api.v1 import locks as lock_routes
from app.api.v1 import projects as project_routes
from app.api.v1 import providers as provider_routes
from app.api.v1 import skills as skill_routes
from app.config import settings
from app.db import session as db_session
from app.domain.services import pricing_service, provider_service
from app.errors import AppError
from app.logging import get_logger, request_id_var, setup_logging
from app.mcp import build_mcp_app, session_lifespan as mcp_session_lifespan
from app.runner import get_runner, start_runner, stop_runner

log = get_logger(__name__)


class McpPathNormalize:
    """把 /mcp 归一成 /mcp/，绕开 Starlette 的 307 重定向。

    部分 MCP 客户端对 POST 不跟随重定向，会直接判定连接失败；
    这里在路由前改写 path，/mcp 和 /mcp/ 都能直接命中挂载点。
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "http" and scope.get("path") == "/mcp":
            scope = {**scope, "path": "/mcp/", "raw_path": b"/mcp/"}
        await self.app(scope, receive, send)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    setup_logging(settings.debug)
    log.info("启动中 env=%s db=%s", settings.app_env, settings.db_name)

    await db_session.ping()
    log.info("数据库连接正常")

    settings.storage_root.mkdir(parents=True, exist_ok=True)
    # 技能落地目录单独建，和资产分开（清理资产时不会误删技能）
    settings.skills_root.mkdir(parents=True, exist_ok=True)

    # 价目表首次启动落库；管理员改过的价不会被覆盖
    await pricing_service.seed_on_startup()
    # 供应商配置：.env 里已有的 key 迁进库，界面上就能看到"已配置"
    await provider_service.seed_on_startup()

    # 任务执行器先起：进程重启后未完成的任务会被自动捡回来继续跑
    await start_runner()

    async with mcp_session_lifespan():
        log.info("MCP 已挂载 %s", "/mcp")
        log.info("就绪 http://%s:%s", settings.app_host, settings.app_port)
        yield

    await stop_runner()
    await db_session.dispose()
    log.info("已关闭")


def create_app() -> FastAPI:
    app = FastAPI(
        title="AI 漫剧制作平台",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if settings.debug else None,
        redoc_url=None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.frontend_origin],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-Id"],
    )
    app.add_middleware(McpPathNormalize)

    @app.middleware("http")
    async def _request_context(request: Request, call_next):  # type: ignore[no-untyped-def]
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        request_id_var.set(rid)
        response = await call_next(request)
        response.headers["X-Request-Id"] = rid
        return response

    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.http_status, content=exc.to_payload())

    @app.exception_handler(RequestValidationError)
    async def _validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "code": "validation_error",
                "message": "请求参数不合法",
                "detail": exc.errors(),
            },
        )

    app.include_router(auth_routes.router, prefix="/api/v1")
    app.include_router(project_routes.router, prefix="/api/v1")
    app.include_router(lock_routes.router, prefix="/api/v1")
    app.include_router(director_routes.router, prefix="/api/v1")
    app.include_router(asset_routes.router, prefix="/api/v1")
    app.include_router(generation_routes.router, prefix="/api/v1")
    app.include_router(billing_routes.router, prefix="/api/v1")
    app.include_router(provider_routes.router, prefix="/api/v1")
    app.include_router(skill_routes.router, prefix="/api/v1")
    app.include_router(agent_routes.router, prefix="/api/v1")
    app.include_router(canvas_routes.router, prefix="/api/v1")

    # WorkBuddy 连接器入口（streamableHttp）
    app.mount("/mcp", build_mcp_app())

    @app.get("/healthz", tags=["system"])
    async def healthz() -> dict[str, Any]:
        db_ok = "ok"
        try:
            await db_session.ping()
        except Exception as exc:  # pragma: no cover
            db_ok = f"error: {exc}"
        runner_health = get_runner().health()
        return {
            "status": "ok",
            "db": db_ok,
            "runner": "ok" if runner_health["running"] > 0 else "stopped",
            "runner_detail": runner_health,
            "storage": str(settings.storage_root),
            "version": app.version,
        }

    return app


app = create_app()
