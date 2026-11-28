# ADR 0002: Use PostgreSQL with pgvector

- Status: Accepted for Phase 0
- Date: 2026-11-28

## Context

ALITA's confirmed data direction is PostgreSQL with pgvector. The foundation
needs a local database and a repeatable migration path before domain models are
introduced.

## Decision

Use PostgreSQL 16 with the pgvector-enabled container image. Use SQLAlchemy for
database connectivity and Alembic for schema migrations. The initial migration
enables the vector extension; it creates no product tables.

## Consequences

The local database matches the selected production technology. The database
health check verifies connectivity, while future schema changes can be
versioned as migrations.
