"""The interactive API documentation, in development only (Express has none).

FastAPI's pages load Swagger UI and ReDoc from cdn.jsdelivr.net, and Swagger UI starts with one
inline script, which the API's Content-Security-Policy (Helmet's: script-src 'self') blocks.
These two pages therefore send their own policy, which differs from the API's only where the
pages need it:

- script-src also allows https://cdn.jsdelivr.net and the exact inline script, by its SHA-256
  hash (never 'unsafe-inline');
- img-src also allows FastAPI's favicon (https://fastapi.tiangolo.com) and, on the ReDoc page
  only, ReDoc's logo (https://cdn.redoc.ly);
- worker-src allows blob: workers (ReDoc).

Every other header, and the policy of every other response (the OpenAPI schema included), is
unchanged. None of these routes exists outside development (Settings.docs_enabled).
"""

import base64
import hashlib
import re
from typing import Final

from fastapi import FastAPI
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from starlette.responses import HTMLResponse

OPENAPI_URL: Final = "/openapi.json"
_INLINE_SCRIPT: Final = re.compile(r"<script>(.*?)</script>", re.DOTALL)


def documentation_policy(html: str, *, image_sources: str = "") -> str:
    hashes = " ".join(
        f"'sha256-{base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()}'"
        for script in _INLINE_SCRIPT.findall(html)
    )
    script_sources = " ".join(part for part in ("'self' https://cdn.jsdelivr.net", hashes) if part)
    return (
        "default-src 'self';base-uri 'self';font-src 'self' https: data:;form-action 'self';"
        f"frame-ancestors 'self';img-src 'self' data: https://fastapi.tiangolo.com{image_sources};object-src 'none';"
        f"script-src {script_sources};script-src-attr 'none';style-src 'self' https: 'unsafe-inline';"
        "worker-src 'self' blob:;upgrade-insecure-requests"
    )


def _page(page: HTMLResponse, *, image_sources: str = "") -> tuple[str, dict[str, str]]:
    html = bytes(page.body).decode()
    return html, {"content-security-policy": documentation_policy(html, image_sources=image_sources)}


def add_documentation_routes(app: FastAPI) -> None:
    swagger_html, swagger_headers = _page(get_swagger_ui_html(openapi_url=OPENAPI_URL, title=f"{app.title} - Docs"))
    redoc_html, redoc_headers = _page(
        get_redoc_html(openapi_url=OPENAPI_URL, title=f"{app.title} - ReDoc"), image_sources=" https://cdn.redoc.ly"
    )

    @app.get("/docs", include_in_schema=False)
    def swagger_page() -> HTMLResponse:
        return HTMLResponse(swagger_html, headers=swagger_headers)

    @app.get("/redoc", include_in_schema=False)
    def redoc_page() -> HTMLResponse:
        return HTMLResponse(redoc_html, headers=redoc_headers)
