# ADR 0003: Defer Redis and voice implementation

- Status: Accepted for Phase 0
- Date: 2026-11-28

## Context

The product direction allows Redis where needed and defines LiveKit Agents for
future realtime voice. No Phase 0 workflow needs caching, queued work, or voice.

## Decision

Do not include Redis or LiveKit dependencies in the initial stack. Reserve
`workers/voice-agent` for a separately deployed voice worker in a later
approved phase.

## Consequences

The initial local stack has fewer services and dependencies. Voice transport,
provider selection, and any queue/cache requirements remain decisions for a
future phase.
