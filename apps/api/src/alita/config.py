import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str
    web_origins: tuple[str, ...]


def load_settings() -> Settings:
    origins = os.getenv("WEB_ORIGINS", "http://localhost:5173")
    return Settings(
        database_url=os.getenv(
            "DATABASE_URL",
            "postgresql+psycopg://localhost/alita",
        ),
        web_origins=tuple(
            origin.strip() for origin in origins.split(",") if origin.strip()
        ),
    )


settings = load_settings()
