from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, Response

from .api.routes import router, unlock
from .api.schemas import ErrorResponse, Readiness, SessionInfo
from .api.security import development_docs, install_security
from .core.config import Settings
from .core.errors import ApiError
from .database.postgres import transaction
from .database.storage import Storage
from .services import live
from .services.worker import Worker

settings = Settings()
storage = Storage()


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        async with (live.provider(app.state.access) as model,
                    Worker(app.state.transaction, storage, app.state.settings, access=app.state.access, model=model)):
            yield
    finally:
        storage.close()


async def health() -> dict[str, str]:
    """Report process liveness without contacting external services."""
    return {"status": "ok"}


def ready(response: Response):
    checks = storage.readiness()
    available = all(value == "ok" for value in checks.values())
    response.status_code = 200 if available else 503
    return {"status": "ready" if available else "unavailable", "checks": checks}


def create_app(config: Settings) -> FastAPI:
    api = FastAPI(title="WAVE", lifespan=lifespan, docs_url=None, redoc_url=None,
                  description="Start with POST /api/v1/sessions. The browser manages the HttpOnly cookie. "
                              "Use the same origin for mutations. Live AI is disabled.",
                  openapi_url=None if config.production else "/openapi.json", redirect_slashes=False)
    api.state.settings = config
    api.state.access = live.configured(config)

    def open_transaction():
        try:
            return transaction(storage.engine)
        except Exception:
            raise ApiError("STORAGE_UNAVAILABLE") from None

    api.state.transaction = open_transaction
    install_security(api, config)
    api.get("/health")(health)
    api.get("/ready", response_model=Readiness, responses={503: {"model": Readiness}})(ready)
    api.include_router(router)
    api.post("/api/v1/sessions/unlock", status_code=200 if config.live_ai_enabled else 403,
             response_model=SessionInfo if config.live_ai_enabled else ErrorResponse,
             responses=router.responses)(unlock)
    if not config.production:
        development_docs(api)
    return api


app = create_app(settings)


if __name__ == "__main__":
    uvicorn.run(app, host=settings.backend_host, port=settings.backend_port, access_log=False, proxy_headers=False)
