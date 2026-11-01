"""把 MCP server 挂到 FastAPI。

要点：streamable_http_app 自带 lifespan，必须在主 app 的 lifespan 里跑
session_manager，否则无状态会话管理不生效、请求直接 400。
"""

from __future__ import annotations

from starlette.applications import Starlette

from app.mcp.server import mcp


def build_mcp_app() -> Starlette:
    """内部路径设为 "/"，由 FastAPI 用 mount("/mcp") 承载。"""
    return mcp.streamable_http_app(streamable_http_path="/")


def session_lifespan():
    """返回 MCPServer 的 session manager 生命周期上下文。"""
    return mcp.session_manager.run()
