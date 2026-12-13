import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from alita import mfa, rls
from alita.ai.provider import get_engine as get_ai
from alita.config import settings
from alita.database import get_engine
from alita.health import router as health_router
from alita.logging_config import configure_logging
from alita.routers.accommodations import router as accommodations_router
from alita.routers.admin import router as admin_router
from alita.routers.analytics import router as analytics_router
from alita.routers.assignments import router as assignments_router
from alita.routers.auth import router as auth_router
from alita.routers.calibration import router as calibration_router
from alita.routers.learning_goals import router as learning_goals_router
from alita.routers.mfa import router as mfa_router
from alita.routers.review import router as review_router
from alita.routers.sso import router as sso_router
from alita.routers.submissions import router as submissions_router
from alita.routers.viva_media import router as viva_media_router

configure_logging()
logger = logging.getLogger(__name__)


def check_row_level_security() -> None:
    """With DB_RLS on, say loudly at startup whether PostgreSQL will
    actually enforce it for the role the API connects as."""
    if not rls.enabled():
        return
    try:
        with get_engine().connect() as connection:
            problems = rls.enforcement_problems(connection)
    except Exception as exc:  # startup must not die on a check
        logger.error("rls_check_failed", extra={"error_type": type(exc).__name__})
        return
    if problems:
        logger.error("rls_not_enforced", extra={"problems": problems})
    else:
        logger.info("rls_enforced")


def check_mfa_key() -> None:
    """Refuse to start with a malformed MFA_SECRET_KEY, or without one in
    production: two-step sign-in secrets would otherwise be stored readable
    (see alita.mfa). Development without a key stores them readable."""
    try:
        mfa.check_key()
    except mfa.KeyProblem as exc:
        logger.error("mfa_secret_key_invalid", extra={"problem": str(exc)})
        raise
    if not settings.mfa_secret_key:
        logger.warning("mfa_secret_key_missing")


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    check_row_level_security()
    check_mfa_key()
    yield


app = FastAPI(title="ALITA API", version="0.2.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.web_origins),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["content-type", "x-alita-csrf"],
)
app.include_router(health_router)
app.include_router(auth_router)
app.include_router(mfa_router)
app.include_router(sso_router)
app.include_router(assignments_router)
app.include_router(submissions_router)
app.include_router(admin_router)
app.include_router(analytics_router)
app.include_router(viva_media_router)
app.include_router(review_router)
app.include_router(learning_goals_router)
app.include_router(calibration_router)
app.include_router(accommodations_router)


@app.get("/api/v1/meta", tags=["meta"])
def meta() -> dict[str, str]:
    engine = get_ai()
    return {"engine": engine.name, "engine_label": engine.label, "version": app.version}


@app.middleware("http")
async def log_request(
    request: Request,
    call_next: RequestResponseEndpoint,
) -> Response:
    request_id = str(uuid4())
    request.state.request_id = request_id
    started_at = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/api/"):
            # API responses are data, never documents: block script execution
            # even if an uploaded file is opened directly in a tab.
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; media-src 'self'; frame-ancestors 'none'; sandbox"
            )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response
    finally:
        logger.info(
            "http_request_completed",
            extra={
                "request_id": request_id,
                "http_method": request.method,
                "http_status": status_code,
                "duration_ms": round((time.perf_counter() - started_at) * 1000, 2),
            },
        )
