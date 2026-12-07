"""Workspace context shared by HTTP requests and their background work."""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from fastapi import FastAPI, Request, Response
from sqlalchemy import String, text
from sqlalchemy.orm import Mapped, mapped_column
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import JSONResponse

from app.database import Base, SessionFactory

DEFAULT_DOCUMENT_WORKSPACE = "demo"
WORKSPACE_HEADER = "X-Workspace-Code"
_CODE_FORMAT = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
_active_workspace: ContextVar[str | None] = ContextVar("active_workspace", default=None)


class Workspace(Base):
    __tablename__ = "workspaces"

    code: Mapped[str] = mapped_column(String(32), primary_key=True)


def active_workspace() -> str | None:
    return _active_workspace.get()


def document_workspace() -> str:
    # Internal scripts without a request context use the original demo library.
    return active_workspace() or DEFAULT_DOCUMENT_WORKSPACE


@contextmanager
def workspace_scope(code: str | None) -> Iterator[None]:
    token = _active_workspace.set(code)
    try:
        yield
    finally:
        _active_workspace.reset(token)


def install_workspace_middleware(app: FastAPI) -> None:
    @app.get("/api/workspaces/current")
    async def check_workspace() -> dict[str, bool]:
        async with SessionFactory() as session:
            # Also recognize codes used by clients that predate the registry.
            exists = await session.scalar(text("""
                SELECT EXISTS (
                    SELECT 1 FROM workspaces WHERE code = :code
                    UNION ALL SELECT 1 FROM documents WHERE workspace_code = :code
                    UNION ALL SELECT 1 FROM chat_sessions WHERE workspace_code = :code
                    UNION ALL SELECT 1 WHERE :code = :demo
                )
            """), {"code": active_workspace(), "demo": DEFAULT_DOCUMENT_WORKSPACE})
        return {"exists": bool(exists)}

    @app.post("/api/workspaces/current")
    async def register_workspace() -> dict[str, bool]:
        async with SessionFactory.begin() as session:
            await session.execute(text("""
                INSERT INTO workspaces (code) VALUES (:code)
                ON CONFLICT (code) DO NOTHING
            """), {"code": active_workspace()})
        return {"exists": True}

    @app.middleware("http")
    async def scope_request(request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.scope["path"]
        root_path = request.scope.get("root_path", "")
        if root_path and path.startswith(root_path + "/"):
            path = path[len(root_path):]
        if not any(path == prefix or path.startswith(prefix + "/")
                   for prefix in ("/api/documents", "/api/chat", "/api/workspaces")):
            return await call_next(request)

        values = request.headers.getlist(WORKSPACE_HEADER)
        code = values[0].strip().lower() if values else ""
        if len(values) > 1 or (code and _CODE_FORMAT.fullmatch(code) is None):
            error = ("INVALID_WORKSPACE_CODE", "工作区代码格式无效。")
        elif not code:
            error = ("WORKSPACE_CODE_REQUIRED", "请输入工作区代码。")
        else:
            with workspace_scope(code):
                response = await call_next(request)
            response.headers["Cache-Control"] = "no-store"
            return response

        return JSONResponse({"error_code": error[0], "message": error[1]}, status_code=400,
                            headers={"Cache-Control": "no-store"})
