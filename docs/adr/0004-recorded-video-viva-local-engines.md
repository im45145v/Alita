# ADR 0004: Recorded video viva with free local speech engines

- Status: Accepted for the MVP (branch `feat/mba-saas-mvp`)
- Date: 2026-12-01
- Refines: ADR 0003 (Redis and LiveKit stay deferred)

## Context

ALITA's viva is a video interview: the student must answer on camera so
faculty can see and hear them explain their own work. The first MVP shipped a
text chat, which does not prove ownership (another AI can type the answers).
Constraints: no paid AI, speech or video APIs; student media must not leave
the institution's deployment; it must work on ordinary laptops and campus
networks; it must run on the single API host used today.

## Decision

1. **Recorded, turn-by-turn interview, not a live call.** For each question
   the browser records one answer (`getUserMedia` + `MediaRecorder`, WebM) and
   uploads it to `POST /api/v1/interviews/{id}/video-answers`. The existing
   adaptive state machine picks the next question from the transcript.
2. **Speech-to-text on the server with faster-whisper** (`base.en`, int8, CPU).
   If no server engine is installed, the browser may send an **on-device**
   Web Speech transcript (only when `processLocally` is available); otherwise
   the student uses a labelled typed fallback. Cloud Web Speech is not used.
3. **Examiner voice with Piper** (local neural TTS), served per question and
   cached per institution; browser `localService` voices as a fallback.
4. **Measured signals only:** speech energy (PyAV + NumPy) and face presence
   (OpenCV Haar cascade, ~1 fps). No identity matching or proctoring score.
5. **Storage:** recordings go through the existing `ObjectStore` under the
   institution prefix and are remuxed (stream copy) for seeking. Metadata
   (key, hashes, engine, segments, signals, flags) is written once into the
   append-only `interview_turns.meta`. `interviews.media` holds consent, the
   device check and re-record counters (migration `0003_video_viva`).
6. **Access:** the owning student and the course's faculty only; admins and
   other tenants get 404. Faculty playback is audited.
7. Media engines are an optional `media` extra; the API, tests and CI run
   without them.

## Consequences

- Zero marginal cost per viva minute and no AI vendor processing student
  faces or voices.
- Transcription runs inline (~1 s per answer on 8 CPU cores). At cohort scale
  it should move to the reserved worker with a queue (this is when Redis or
  a Postgres-backed queue becomes justified). Done in ADR 0005 with a
  PostgreSQL job table and `python -m alita.worker`, behind `JOB_MODE=queue`.
- A live duplex AI examiner (LiveKit, `workers/voice-agent`) remains possible
  later and can reuse the same interview state machine and storage.
- First boot downloads ~210 MB of open model weights from Hugging Face.
