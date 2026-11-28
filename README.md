# ALITA

Adaptive Learning & Intelligent Teaching Assistant.

ALITA is a domain-independent academic project assessment and viva platform.
This repository contains the Phase 0 project foundation; assessment, AI, voice,
authentication, and institutional workflows are not implemented yet.

## Prerequisites

- Docker Engine with Docker Compose v2
- Node.js 22 or newer and npm 10 or newer (for local frontend development)
- Python 3.12 or newer (for local backend development)

## Start the application

```sh
cp .env.example .env
docker compose up --build
```

The frontend is at <http://localhost:5173>, the API at
<http://localhost:8000>, and interactive API documentation at
<http://localhost:8000/docs>. The API readiness endpoint at
<http://localhost:8000/health/ready> verifies its PostgreSQL connection.

The Compose database uses local-only development credentials. Do not reuse
them outside local development. To apply database migrations:

```sh
docker compose exec api alembic -c alembic.ini upgrade head
```

Stop the services with `docker compose down`. Add `-v` only when you intend to
delete the local PostgreSQL data volume and the disposable frontend dependency
cache.

## Local quality checks

Install frontend dependencies and run its checks:

```sh
npm ci
npm run check
```

Install and check the backend:

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -e "apps/api[dev]"
ruff check apps/api/src apps/api/tests
ruff format --check apps/api/src apps/api/tests
mypy apps/api/src
pytest apps/api/tests
```

See [the development workflow](docs/development.md) for running either app
outside Compose and for database configuration.

## Project documentation

- [Architecture overview](docs/architecture.md)
- [System architecture](docs/architecture/system-architecture.md)
- [Architecture decisions](docs/architecture/architecture-decisions.md)
- [Component design](docs/architecture/component-design.md)
- [Database design](docs/database/database-design.md)
- [API design](docs/api/api-design.md)
- [Security architecture](docs/security/security-architecture.md)
- [Deployment architecture](docs/architecture/deployment-architecture.md)
- [Security audit](docs/security/security-audit.md)
- [Threat model](docs/security/threat-model.md)
- [Production readiness](docs/architecture/production-readiness.md)
- [Development workflow](docs/development.md)
- [Architecture decision records](docs/adr/)
