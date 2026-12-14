"""Express's route matching on top of FastAPI's router.

Express (router 2, path-to-regexp 8, default options) matches paths case-insensitively and
accepts one trailing slash (/API/Provider/ is /api/provider), never redirects, and answers a
HEAD request with the GET route. FastAPI matches exactly, redirects trailing slashes (turned
off in app.main) and answers HEAD with 405. This middleware bridges the difference without
touching FastAPI's internals: when a request path matches one of the application's route
templates in Express's way, it is rewritten to that template's spelling. Only the static parts
change; path parameters keep the client's exact text, and the query string and raw path are
untouched. A HEAD request is passed on as GET (Express runs the GET handler); the outer
ResponseHeadersMiddleware drops the body.

The templates are the paths of the API routers (app.main passes them), so the documentation
pages, which exist only in development, keep FastAPI's exact matching.

FastAPI matches the percent-decoded path, while Express matches the encoded one, so a static
segment written with escapes (/api/%68ealth) reaches the route here but not in Express.
"""

import re
from collections.abc import Iterable
from typing import Final

from fastapi import APIRouter
from fastapi.routing import APIRoute
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.errors import ORIGINAL_METHOD_KEY

_PARAMETER: Final = re.compile(r"\{[^}]+\}")


class _Template:
    def __init__(self, path: str) -> None:
        self.static_parts = _PARAMETER.split(path)
        pattern = "([^/]+)".join(re.escape(part) for part in self.static_parts)
        optional_slash = "" if path.endswith("/") else "/?"
        self.pattern = re.compile(f"{pattern}{optional_slash}", re.IGNORECASE)

    def canonical(self, path: str) -> str | None:
        match = self.pattern.fullmatch(path)
        if match is None:
            return None
        values = [*match.groups(), ""]  # one value after each static part but the last
        return "".join(part + value for part, value in zip(self.static_parts, values, strict=True))


def route_paths(routers: Iterable[APIRouter]) -> list[str]:
    """The path templates of the routers' API routes, in order."""
    return [route.path for router in routers for route in router.routes if isinstance(route, APIRoute)]


class ExpressRoutingMiddleware:
    def __init__(self, app: ASGIApp, *, paths: Iterable[str]) -> None:
        self.app = app
        self._static_paths = frozenset(path for path in paths if not _PARAMETER.search(path))
        self._templates = [_Template(path) for path in dict.fromkeys(paths)]

    def _canonical_path(self, path: str) -> str:
        if path in self._static_paths:
            return path  # an exact static match needs no rewriting
        for template in self._templates:
            canonical = template.canonical(path)
            if canonical is not None:
                return canonical
        return path

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            path = self._canonical_path(scope["path"])
            method = scope["method"]
            if path != scope["path"] or method == "HEAD":
                routed_method = "GET" if method == "HEAD" else method
                scope = {**scope, "path": path, "method": routed_method, ORIGINAL_METHOD_KEY: method}
        await self.app(scope, receive, send)
