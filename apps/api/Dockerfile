FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/data/models/hf \
    HF_HUB_DISABLE_TELEMETRY=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
RUN groupadd --system --gid 10001 alita \
    && useradd --system --uid 10001 --gid alita --no-create-home alita
COPY --chown=10001:10001 pyproject.toml ./
COPY --chown=10001:10001 src ./src
COPY --chown=10001:10001 alembic.ini ./
COPY --chown=10001:10001 alembic ./alembic
COPY --chown=10001:10001 start.sh ./start.sh
COPY --chown=10001:10001 worker.sh ./worker.sh
# INSTALL_MEDIA=false builds a slimmer image without local speech engines.
ARG INSTALL_MEDIA=true
RUN if [ "$INSTALL_MEDIA" = "true" ]; then EXTRAS="dev,media"; else EXTRAS="dev"; fi \
    && python -m pip install --no-cache-dir ".[${EXTRAS}]" \
    && mkdir -p /data/storage /data/models && chown -R 10001:10001 /data

EXPOSE 8000
USER 10001:10001
CMD ["uvicorn", "alita.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload", "--no-access-log"]
