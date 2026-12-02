"""Workspace context shared by HTTP requests and their background work."""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from fastapi import FastAPI, Request, Response
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import JSONResponse

DEFAULT_DOCUMENT_WORKSPACE = "demo"
WORKSPACE_HEADER = "X-Workspace-Code"
_CODE_FORMAT = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
_active_workspace: ContextVar[str | None] = ContextVar("active_workspace", default=None)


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
    @app.middleware("http")
    async def scope_request(request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.scope["path"]
        root_path = request.scope.get("root_path", "")
        if root_path and path.startswith(root_path + "/"):
            path = path[len(root_path):]
        if not any(path == prefix or path.startswith(prefix + "/")
                   for prefix in ("/api/documents", "/api/chat")):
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
