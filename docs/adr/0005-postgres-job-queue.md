# ADR 0005: Background viva processing on a PostgreSQL job queue

- Status: Accepted (branch `feat/viva-background-worker`)
- Date: 2026-12-13
- Refines: ADR 0003 (Redis stays deferred), ADR 0004 (transcription inline)

## Context

ADR 0004 transcribes each recorded viva answer inside the upload request:
remux, speech energy and face presence, faster-whisper, then the next
adaptive question. That is about a second per answer on an 8-core host and
fine for a class. A cohort of 300 to 1,000 students sitting the viva in the
same window would tie up API workers for the length of every transcription,
and a slow or crashing engine fails the student's upload. We need the work
out of the request, with retries, without adding a broker: the product's
deployment promise is one database and one API image.

## Decision

1. **A job table in the existing PostgreSQL database** (`background_jobs`,
   migration `0009_background_jobs`): tenant-scoped by `institution_id`,
   with `kind`, a JSON `payload` (ids and measured facts, never media),
   `status` (queued, running, done, failed), `attempts`/`max_attempts`,
   `run_after`, `locked_at`/`locked_by`, `last_error` and timestamps.
2. **Claiming** uses `SELECT ... FOR UPDATE SKIP LOCKED LIMIT 1` followed by
   a guarded `UPDATE ... WHERE status = 'queued'`, committed at once. Any
   number of worker processes can share the table without taking the same
   job (a PostgreSQL test proves it). SQLite, used by the unit tests, gets
   the guarded update only.
3. **Worker**: `python -m alita.worker` (in the API package, same image; it
   is a process mode of the modular monolith, so it does not live in the
   reserved `workers/` directory, which stays for a separately deployed
   voice agent). It polls, runs one job at a time, commits a job's effects
   together with its completion, retries errors with exponential backoff
   (5 s, 10 s, 20 s, capped at 5 minutes), recovers a job left `running`
   longer than `JOB_STALE_SECONDS` (its worker died), stops gracefully on
   SIGTERM or SIGINT after the current job, and has a `--once` mode for
   tests and cron.
4. **`JOB_MODE=inline|queue`**, default `inline`, so existing deployments
   and CI behave exactly as before. In queue mode the upload request still
   does every check that depends on when the recording arrived (container
   probe, duration against the question window, replay detection, consent,
   open question) and stores the file, then enqueues a job and returns
   `202` at once. The worker does the rest with the same code the inline
   path uses (`alita.viva_answers`).
5. **The turn log stays append-only with no update path.** Nothing is
   written to `interview_turns` until the answer is fully processed; the
   worker then appends the student turn (transcript, flags, media metadata)
   and the next question in one transaction, exactly as inline mode does.
   While a job is pending, `interviews.media.processing` (a mutable,
   non-evidence column) holds the job id and question; the open question is
   withheld, and new uploads and typed answers for it are refused with 409.
   The result for the student is left in `interviews.media.answer_outcome`:
   `accepted`, `no_speech` (the one re-record prompt), `no_stt` (type the
   answer instead), `failed` (out of retries; the question is given back and
   the clip deleted) or `superseded`.
6. **Client flow:** the viva page shows "Processing your answer" and polls
   `GET /api/v1/interviews/{id}` (owning student only) every two seconds
   until `processing` clears, then shows the next question or the outcome's
   message. Reloading the page resumes polling.

## Consequences

- No new infrastructure: the queue is backed up, isolated and restored with
  the database, and a job is visible exactly when the state change that
  asked for it commits.
- Throughput scales by running more worker containers
  (`docker compose --profile queue up` starts one). Each loads its own
  copy of the Whisper model.
- PostgreSQL polling is fine for thousands of jobs an hour; `LISTEN/NOTIFY`
  wake-ups, job priorities, per-tenant fairness and a retention job for old
  rows are follow-ups. Redis becomes worth revisiting only if those are not
  enough.
- Recordings must be on storage the worker can read (the shared
  `api_storage` volume today, object storage later).
- Evaluation at the end of the viva also runs in the worker in queue mode,
  since it follows the last answer; document ingestion is still inline.
- With PostgreSQL row-level security (migration 0010) the worker connects
  as the least-privilege role `alita_app`. It claims jobs and finds abandoned
  ones through two `SECURITY DEFINER` functions that return only a job's id
  and institution, then scopes its session to that institution for the rest
  of the job (docs/security/security-architecture.md).
