import logging
import time
from uuid import uuid4

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from alita.config import settings
from alita.health import router as health_router
from alita.logging_config import configure_logging

configure_logging()
logger = logging.getLogger(__name__)
app = FastAPI(title="ALITA API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.web_origins),
    allow_methods=["GET"],
    allow_headers=["*"],
)
app.include_router(health_router)


@app.middleware("http")
async def log_request(
    request: Request,
    call_next: RequestResponseEndpoint,
) -> Response:
    request_id = str(uuid4())
    started_at = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        response.headers["X-Request-ID"] = request_id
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
