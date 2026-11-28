from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from alita.config import settings
from alita.health import router as health_router

app = FastAPI(title="ALITA API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.web_origins),
    allow_methods=["GET"],
    allow_headers=["*"],
)
app.include_router(health_router)
