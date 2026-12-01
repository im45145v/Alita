FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
RUN groupadd --system --gid 10001 alita \
    && useradd --system --uid 10001 --gid alita --no-create-home alita
COPY --chown=10001:10001 pyproject.toml ./
COPY --chown=10001:10001 src ./src
COPY --chown=10001:10001 alembic.ini ./
COPY --chown=10001:10001 alembic ./alembic
COPY --chown=10001:10001 start.sh ./start.sh
RUN python -m pip install --no-cache-dir '.[dev]' \
    && mkdir -p /data/storage && chown -R 10001:10001 /data

EXPOSE 8000
USER 10001:10001
CMD ["uvicorn", "alita.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload", "--no-access-log"]
