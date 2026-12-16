from importlib.metadata import distribution
from ipaddress import ip_address
from secrets import compare_digest

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse
from starlette.exceptions import HTTPException

from ..core.config import Settings
from ..core.errors import ApiError, problem
from ..services.sessions import SessionLimiter


def install_security(app: FastAPI, settings: Settings):
    limits = {"/api/v1/sessions": SessionLimiter(), "/api/v1/sessions/unlock": SessionLimiter()}

    @app.exception_handler(ApiError)
    async def known(request, exc):
        return problem(exc.code)

    @app.exception_handler(RequestValidationError)
    async def validation(request, exc):
        return problem("VALIDATION_ERROR")

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return problem("RESOURCE_NOT_FOUND" if exc.status_code == 404 else "VALIDATION_ERROR",
                       status=exc.status_code)

    @app.middleware("http")
    async def protect(request: Request, call_next):
        path = request.scope["path"]
        if not path.startswith("/api/"):
            return await call_next(request)
        try:
            if settings.production:
                supplied = request.headers.getlist("x-wave-proxy")
                if len(supplied) != 1 or not compare_digest(
                    supplied[0].encode(), settings.proxy_secret.get_secret_value().encode()
                ):
                    return problem("INVALID_ORIGIN")
            elif not request.client or request.client.host not in ("127.0.0.1", "::1"):
                return problem("INVALID_ORIGIN")
            origins = request.headers.getlist("origin")
            mutation = request.method not in ("GET", "HEAD", "OPTIONS")
            if (origins or mutation) and (len(origins) != 1 or origins[0] not in settings.origins):
                return problem("INVALID_ORIGIN")
            if len(request.headers.getlist("idempotency-key")) > 1:
                return problem("VALIDATION_ERROR")
            if request.method == "POST" and path in limits:
                address = request.client.host if request.client else "unknown"
                if settings.production and "x-wave-client-ip" in request.headers:
                    # Only the authenticated proxy may supply a verified client address.
                    try:
                        address = str(ip_address(request.headers["x-wave-client-ip"]))
                    except ValueError:
                        return problem("INVALID_ORIGIN")
                limits[path].admit(address, settings.session_requests_per_ip, settings.session_requests_global)
            if path == "/api/v1/chat" and request.method == "POST":
                body = bytearray()
                async for chunk in request.stream():
                    if len(body) + len(chunk) > 16384:
                        return problem("VALIDATION_ERROR")
                    body.extend(chunk)
                request._body = bytes(body)  # Replay only the bounded body to FastAPI.
            if mutation and (path in ("/api/v1/sessions", "/api/v1/sessions/me") or path.endswith("/reindex")):
                async for chunk in request.stream():
                    if chunk:
                        return problem("VALIDATION_ERROR")
            response = await call_next(request)
            response.headers["Cache-Control"] = "no-store"
            return response
        except ApiError as exc:
            return problem(exc.code)
        except Exception:
            # Never log raw request bodies, cookies or upstream exception strings.
            return problem("INTERNAL_ERROR")

    app.add_middleware(CORSMiddleware, allow_origins=settings.origins, allow_credentials=True,
                       allow_methods=["GET", "POST", "DELETE"], allow_headers=["Content-Type", "Idempotency-Key"])


def development_docs(app: FastAPI):
    static = distribution("swagger-ui-python").locate_file("swagger_ui/static")

    @app.get("/docs", include_in_schema=False)
    def docs():
        return get_swagger_ui_html(
            openapi_url="/openapi.json", title="WAVE API", swagger_js_url="/docs/swagger-ui-bundle.js",
            swagger_css_url="/docs/swagger-ui.css", swagger_favicon_url="data:,",
            swagger_ui_parameters={"validatorUrl": None, "withCredentials": True},
        )

    @app.get("/docs/{asset}", include_in_schema=False)
    def assets(asset: str):
        if asset not in ("swagger-ui-bundle.js", "swagger-ui.css"):
            raise ApiError("RESOURCE_NOT_FOUND")
        return FileResponse(static / asset)
