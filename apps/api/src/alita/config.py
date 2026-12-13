import os
from dataclasses import dataclass
from pathlib import Path


def _bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    database_url: str
    web_origins: tuple[str, ...]
    environment: str
    session_ttl_hours: int
    cookie_secure: bool
    storage_dir: Path
    max_upload_mb: int
    ai_provider: str
    ai_base_url: str | None
    ai_model: str | None
    ai_api_key: str | None
    ai_allow_remote: bool
    stt_engine: str
    whisper_model: str
    tts_engine: str
    piper_voice: str
    model_dir: Path
    max_video_mb: int
    max_answer_seconds: int
    web_base_url: str
    setup_link_ttl_hours: int
    oidc_redirect_uri: str
    oidc_allow_http: bool
    job_mode: str
    worker_poll_seconds: float
    job_stale_seconds: int
    job_max_attempts: int
    db_rls: bool
    mfa_secret_key: str | None
    demo_require_two_step: bool

    @property
    def queue_jobs(self) -> bool:
        return self.job_mode == "queue"

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


def load_settings() -> Settings:
    origins = os.getenv("WEB_ORIGINS", "http://localhost:5173")
    web_base_url = (os.getenv("WEB_BASE_URL") or origins.split(",")[0].strip()).rstrip(
        "/"
    )
    return Settings(
        database_url=os.getenv(
            "DATABASE_URL",
            "postgresql+psycopg://localhost/alita",
        ),
        web_origins=tuple(
            origin.strip() for origin in origins.split(",") if origin.strip()
        ),
        environment=os.getenv("ALITA_ENV", "development").strip().lower(),
        session_ttl_hours=int(os.getenv("SESSION_TTL_HOURS", "12")),
        cookie_secure=_bool("COOKIE_SECURE", False),
        storage_dir=Path(os.getenv("STORAGE_DIR", "/tmp/alita-storage")),
        max_upload_mb=int(os.getenv("MAX_UPLOAD_MB", "20")),
        # "heuristic" is the deterministic offline engine (no network, no cost).
        # "openai_compatible" targets a self-hosted endpoint such as Ollama/vLLM.
        ai_provider=os.getenv("AI_PROVIDER", "heuristic").strip().lower(),
        ai_base_url=os.getenv("AI_BASE_URL") or None,
        ai_model=os.getenv("AI_MODEL") or None,
        ai_api_key=os.getenv("AI_API_KEY") or None,
        # Remote (non-localhost) LLM endpoints are refused unless explicitly
        # allowed, so a stray API key in the environment never incurs cost.
        ai_allow_remote=_bool("AI_ALLOW_REMOTE", False),
        # Local, free media engines only. "auto" uses them when installed.
        stt_engine=os.getenv("STT_ENGINE", "auto").strip().lower(),
        whisper_model=os.getenv("WHISPER_MODEL", "base.en"),
        tts_engine=os.getenv("TTS_ENGINE", "auto").strip().lower(),
        piper_voice=os.getenv("PIPER_VOICE", "en_US-lessac-medium"),
        model_dir=Path(os.getenv("MODEL_DIR", "/tmp/alita-models")),
        max_video_mb=int(os.getenv("MAX_VIDEO_MB", "150")),
        max_answer_seconds=int(os.getenv("MAX_ANSWER_SECONDS", "180")),
        # Where account setup links point. Defaults to the first web origin.
        web_base_url=web_base_url,
        setup_link_ttl_hours=int(os.getenv("SETUP_LINK_TTL_HOURS", "168")),
        # Where an institution's sign-in provider sends people back. The web
        # server proxies /api to the API, so by default it is on the web
        # origin; register exactly this address with the provider.
        oidc_redirect_uri=os.getenv("OIDC_REDIRECT_URI")
        or f"{web_base_url}/api/v1/auth/oidc/callback",
        # Providers must use HTTPS. Plain HTTP only for a local test provider.
        oidc_allow_http=_bool("OIDC_ALLOW_HTTP", False),
        # "inline" processes each viva answer inside the upload request.
        # "queue" stores it, returns at once and leaves transcription and
        # media checks to `python -m alita.worker` (PostgreSQL job table).
        job_mode=os.getenv("JOB_MODE", "inline").strip().lower(),
        worker_poll_seconds=float(os.getenv("WORKER_POLL_SECONDS", "1.0")),
        # A job still running this long after a worker claimed it is
        # treated as abandoned (the worker died) and is retried.
        job_stale_seconds=int(os.getenv("JOB_STALE_SECONDS", "600")),
        job_max_attempts=int(os.getenv("JOB_MAX_ATTEMPTS", "3")),
        # Set the per-transaction tenant context that PostgreSQL row-level
        # security reads. Turn on together with connecting as the non-owner
        # role alita_app (see README); off changes nothing.
        db_rls=_bool("DB_RLS", False),
        # Encrypts stored two-step sign-in secrets (AES-256-GCM, alita.mfa):
        # base64 of 32 random bytes. Required in production; in development
        # without it they are stored readable. Keep it out of the repository
        # and the database.
        mfa_secret_key=os.getenv("MFA_SECRET_KEY") or None,
        # Outside production the seeded demo accounts skip the required
        # two-step sign-in, so a demo needs no authenticator app. Set this to
        # see the admin's setup step in a demo. Production ignores it: two-step
        # is always required there.
        demo_require_two_step=_bool("DEMO_REQUIRE_TWO_STEP", False),
    )


settings = load_settings()
