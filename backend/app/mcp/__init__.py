"""MCP 包：对外暴露 build_mcp_app 供主应用挂载。"""

from app.mcp.mount import build_mcp_app, session_lifespan

__all__ = ["build_mcp_app", "session_lifespan"]
