# Local infrastructure

The root `docker-compose.yml` runs the web app, FastAPI service, and
PostgreSQL 16 with pgvector for local development. Redis is not included:
Phase 0 has no workload that requires a cache or queue.

The Compose file uses local development defaults so `docker compose up --build`
works immediately. Copy `.env.example` to `.env` to override those values.
These settings are not suitable for a shared or production environment.

PostgreSQL health is checked with `pg_isready`; the API readiness check issues
a database query; and the web health check requests the Vite development page.
