# ADR 0001: Start with a modular monolith

- Status: Accepted for Phase 0
- Date: 2026-11-28

## Context

ALITA needs clear frontend, API, shared-contract, and future voice-worker
boundaries without the operational cost of multiple backend services.

## Decision

Keep the initial API in one FastAPI application, with the web client and future
voice worker in separate repository directories. Do not add a message broker or
service framework before a workflow requires one.

## Consequences

Local development and deployment remain simple. Future components can be
separated at their existing boundaries if justified by operational needs.
