# ALITA

Adaptive Learning & Intelligent Teaching Assistant: AI-assisted **project
evaluation plus a recorded video viva** for universities, built first for
**MBA / PGP programmes** (term projects, capstones, summer internships, live
cases, dissertations).

ALITA evaluates a student's project against the faculty's rubric, **cites the
exact passages** behind every recommended mark, and then runs an **adaptive
video viva**: an examiner asks questions grounded in the student's own
submission, the student answers **on camera**, and follow-ups adapt to what
they actually said. Faculty **replay each answer next to its transcript** and
the evidence-cited review, override with reasons, and release the official
result. The AI's output is a recommendation, never the grade.

See [PRODUCT.md](PRODUCT.md) for the product brief (ICP, differentiation,
packaging hypotheses, risks, and next priorities).

## What works today (MVP vertical slice)

| Area                | What you can do                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| ------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Multi-tenant SaaS   | Institutions, flexible organisation units (programme / term / course / section), course staffing and enrolment, role memberships mapped to **permission codes** (routes never check role names).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| Auth                | Email + password, scrypt hashes, opaque session token in an `HttpOnly`, `SameSite=Lax` cookie (only its SHA-256 is stored), server-side logout/revocation, CSRF header on mutations, login throttling. **Two-step sign-in** with an authenticator app (TOTP, RFC 6238; secrets encrypted with AES-256-GCM): required for institution admins on password sign-in (the first sign-in walks them through setup before any session exists), optional for everyone else from the **Two-step sign-in** page; 10 one-time recovery codes (stored hashed), replay refusal, moving to a new phone (the old app stays in force until the new one is confirmed). People who sign in through their institution's OpenID Connect provider skip it.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| Faculty             | Create an assessment from an MBA rubric template, tune criteria and weights, add the optional "Creativity & original thinking" criterion in one click, publish (rubric versions become immutable and content-hashed), see the roster, AI recommendations, integrity signals, cohort analytics.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| Student             | See assigned work, upload PDF / DOCX / PPTX / Markdown / text (text extracted with page / slide / section provenance), track status, take the recorded video viva, see the released result and feedback.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| Video viva          | Camera + mic permission check, self-view, 4-second microphone test, recording consent, then one question at a time: examiner question on screen (read aloud by a local voice), student records an answer on camera (REC indicator, timer, 3-minute cap), upload, local transcription, next adaptive question. No skipping; leaving resumes at the same question. With `JOB_MODE=queue` the upload returns at once and a background worker (`python -m alita.worker`) transcribes and checks the answer while the page shows "Processing your answer" (ADR 0005).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| Faculty playback    | A **viva review panel** shows each question with the answer's clip and its transcript side by side; with timestamps the sentence being spoken is highlighted and clicking a sentence seeks to it. Playback at 1x, 1.5x or 2x (remembered in the browser), keyboard shortcuts (Space or K play and pause, J and L previous and next answer, F and Shift+F next and previous flag, S speed; off while typing), and a list of **viva flags** per answer (no speech, face not visible, typed instead of spoken, check code not heard, long gap, refused replayed or pre-recorded clips): clicking one opens that answer and, where the signal has a time, that point in the clip: the check code at the start, and for no speech, face not visible and picture barely changes the longest such stretch, listed as a range ("0:42 to 1:10") and opened at its start. Seeded demo answers, typed answers, recordings that fail to load and recordings deleted under the retention policy say so and show the transcript. The **review queue** shows each submission's viva flag count and can order the queue "most viva flags first" (kept for "next in queue"). Per-answer analysis, STT engine label, speech duration, face-presence ratio and the device-check record are shown as before. Recordings are institution-scoped: only the student and their course faculty can play them (not other students, not admins, not other tenants). Faculty views are audited. |
| AI evaluation       | Per-criterion recommended marks, performance band, confidence and rationale, each with **citations to submission chunks and viva turns**. Re-runs are kept as immutable history.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| Adaptive viva       | Questions anchored on the student's own claims (problem statement, figures, frameworks, recommendation, implementation). Thin or generic answers get a follow-up probe; strong answers escalate to harder variants. The plan follows the assessment's own rubric: questions tied to criteria the rubric lacks are dropped, every criterion with marks (custom ones included, such as "User research") gets a question quoting the sentence of the submission that best matches it, and the most-weighted criteria are asked first so a short viva does not cut them off. A criterion about creativity, originality or innovation asks which alternatives the student rejected and which idea was their own. The opening ownership question is always asked as an integrity check.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| Integrity signals   | Generic/boilerplate language density, unsourced figures, thin or ungrounded viva answers, answers read verbatim from the report, and measured video signals: **no speech detected** (after one re-record prompt), **face not visible** in most sampled frames, answers **typed instead of recorded**, **check code not heard** (each question shows a random code the student says first), **picture barely changes** (still image), **long gap before answering**, plus report-side **copied from a classmate**, **keyword lists**, **hidden DOCX text** and **instructions aimed at the grader**. Pre-recorded clips longer than the question has been open, replayed bytes, forged containers and replacing an answered question are refused by the server. Faculty can set an assignment to **video only** (default: typed fallback allowed and flagged). See `docs/security/cheat-threat-model.md`. Shown to faculty only, labelled as signals, never as misconduct findings. No proctoring score is invented.                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| Human in the loop   | Faculty decisions are append-only records (AI marks, final marks, reason, reviewer). Overrides require a reason. Release without a completed viva requires explicit confirmation. Students never see AI drafts.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| AI agreement        | Faculty (their own courses) and institution admins (whole institution) see how far the AI's recommended marks agree with the marks faculty confirmed or chose: within 10% of the maximum, exact matches, mean and signed difference (is the AI too generous or too harsh, and on which criterion), override rate and quadratic weighted kappa, overall, per criterion and per AI engine, filterable by assessment and engine. A CSV export has one row per decision with no student names or reasons.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| Blind calibration   | Course faculty add submissions of an assessment to a **blind calibration set** (a random sample, or picked through the API). Any faculty member of the course can then mark those items per criterion on a page that shows the work, the viva transcript and the rubric but not the AI's marks, its evidence, integrity signals, other faculty marks or the student's name. Faculty who already recorded decisions on a submission, or opened its review page while it was in the set (recorded once in the audit trail), cannot mark it blind. Blind marks never change decisions, results or release and students never see them. The AI agreement report shows agreement with blind marks beside the usual figures (all decisions, and the same submissions and criteria), per criterion and per engine, with its own CSV; faculty who can still mark items blind see those figures only once their own blind marks are in, the review queue and roster leave out the AI total of an item they can still mark blind, and the assessment's Analytics tab and the admin overview hide the AI's averages and score distribution (with a note saying why and when they come back) until that person's blind marks for the assessment are in.                                                                                                                                                                                                                         |
| Gap by group        | The AI agreement report also shows, for each course section, each way the viva was answered (spoken, typed instead of recorded, typed under an accommodation) and with or without a viva accommodation, how many students and decisions there are, the AI's mean gap from the faculty decision as a share of the criterion maximum, agreement within one band, and how that gap compares with everyone else in view. Groups with fewer than 5 students show no figures, and another group is hidden where its figures would let a hidden group's be worked out. The page says plainly that a gap is a prompt to look closer, not proof of bias. Same scope, permissions and filters as the report, no blind marks, and a separate per-group CSV. No gender, caste, religion or language background is recorded or inferred.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| Institution admin   | Cohort analytics (criterion averages, distribution, risk mix, faculty override rate), an append-only audit trail, and **roster import**: upload a CSV of students and faculty, see row by row what will happen (new account, enrolment, no change, error), then import all or nothing. New people get a one-time link to set their password (7 days, single use, only the hash is stored); existing people are enrolled without a new link. Where the institution has single sign-on set up, people can sign in with their institution account instead. The platform operator can make that the only way in for the institution's email domains (SSO only); admins then see "Sign-in: institution account only" and no setup links for those people.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| AoL evidence        | Admins define programme **learning goals** (for example LG2 Analytical thinking) and tick which rubric criteria evidence each one. The **assurance-of-learning report** shows, per goal and per course and term, how many students were assessed, their mean attainment and the share below, meeting and exceeding expectations (thresholds per institution, default 60% and 80% of maximum marks), from **released results only**. CSV export with anonymised counts only. Mapping never changes a published rubric or its content hash. Faculty see each criterion's goals on the rubric.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| Recording retention | Each institution can set how many days viva recordings are kept after the result is released (minimum 30; default: keep, nothing deleted). `python -m alita.retention purge [--dry-run] [--institution SLUG]`, run daily from cron, deletes the files that are past it, never for a result that is not released. Transcripts, analysis, decisions and results stay; faculty and students see `Recording deleted on <date> under the institution's retention policy` instead of a player. Each deletion is recorded in an append-only table and each run is audited with counts. Admins set the policy and see the next and last purge on the overview page. The viva consent step shows the student, from the server, what is recorded, who can watch it and how long their institution keeps it; the notice they agreed to is stored with the consent and shown to faculty ("agreed to: recordings deleted 365 days after release") and on the student's recordings card, and a later change of policy does not rewrite it. The purge deletes at the shorter of the current policy and the period the student agreed to, so a policy that later grew or was removed never keeps a recording longer than the student was told; vivas from before notices were stored follow the current policy.                                                                                                                                                                     |
| Accommodations      | Course faculty (for the courses they teach) and institution admins can set **viva accommodations per student** from the assessment page (Accommodations tab): extra time on each answer (1.25x, 1.5x or 2x of the answer cap) and **typed answers allowed** (no reason asked, not counted as an integrity signal, allowed even on a video-only assessment), with a note only staff see. The server looks the accommodation up for each answer and enforces the longer cap; the "long gap before answering" signal keeps its usual 10 minute threshold, and typed answers under an accommodation still get it. Staff cannot set their own accommodation if they are also enrolled as a student. The student sees what applies to them before the viva ("You have 1.5x time on each answer"). Faculty see "accommodation applied" on the evaluation and each typed answer instead of a typed-answer flag, and each answer records the accommodation that applied to it. Every change is audited, without the note's text.                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| Audit               | Sign-ins, assessment/rubric publication, uploads (with file hashes), viva start/finish, every AI run, overrides and releases. Free text is never logged. PostgreSQL triggers make evidence tables append-only. Optional PostgreSQL row-level security makes the database return only the signed-in institution's rows.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |

### Video viva engines: free and local only

| Step           | What actually runs                                                                                                                                                                                                                                                                            | Fallback                                                                                                                                                                                                                                                                          |
| -------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Capture        | Browser `getUserMedia` + `MediaRecorder` (WebM VP8/Opus). Uploaded once per answer to the API's local object store under the institution's prefix, SHA-256 recorded, then stream-copy remuxed (no re-encode) so it is seekable.                                                               | —                                                                                                                                                                                                                                                                                 |
| Speech-to-text | **faster-whisper `base.en`** (open Whisper weights, int8 on CPU) on the Alita server. About 1 s per answer on this 8-core box.                                                                                                                                                                | If the server has no STT engine: the browser's **on-device** speech recognition, only when the browser reports it can run locally (`processLocally`). Cloud-backed Web Speech is deliberately not used. Otherwise a clearly labelled **typed answer** option, flagged to faculty. |
| Examiner voice | **Piper `en_US-lessac-medium`** (local neural TTS) generates each question's audio on the server; cached per institution.                                                                                                                                                                     | An on-device browser voice (`localService` voices only), else on-screen text only.                                                                                                                                                                                                |
| Signals        | Audio energy (speech seconds, longest silent stretch) via PyAV + NumPy; face presence and frame change (longest stretch with no face or a still picture) via OpenCV's bundled Haar frontal-face detector on ~1 frame/second. Presence only: no identity matching, no emotion or gaze scoring. | Without the libraries the signals are reported as "not analysed", never guessed.                                                                                                                                                                                                  |

The UI labels the engine that actually ran ("faster-whisper base.en · runs
locally on the Alita server"), and each answer stores which engine produced its
transcript. Models are downloaded once from public Hugging Face repos
(`python -m alita.media.fetch_models`, ~210 MB) and then run offline. Nothing
is sent to a paid or third-party AI service. Install the engines with
`pip install -e "apps/api[media]"`; the API runs without them.

### AI engine: free and offline by default

The default engine (`AI_PROVIDER=heuristic`) is a **deterministic, rule-based
evaluator** (it is not an LLM, and the UI says so). It needs no API key, sends
no data anywhere and costs nothing, so the product is fully demoable and every
score is reproducible and explainable.

Optionally, point `AI_PROVIDER=openai_compatible` at a **self-hosted**
OpenAI-compatible endpoint (Ollama, vLLM, LM Studio) to rephrase viva
questions and refine scores. LLM output is bounded (±0.15 per criterion),
citations are validated against real chunk IDs (invented ones are dropped),
and any failure falls back to the heuristic engine. Non-local endpoints are
refused unless `AI_ALLOW_REMOTE=true`, so a stray API key cannot cause spend.

## Run it

### Docker Compose

```sh
cp .env.example .env
docker compose up --build
```

- Web app: <http://localhost:5173> (the Vite dev server proxies `/api` to the
  API, so the session cookie stays first-party)
- API docs: <http://localhost:8000/docs>, readiness: <http://localhost:8000/health/ready>

The API container runs `alembic upgrade head`, fetches the free speech models
on first boot when `MEDIA_FETCH_MODELS=true` (about 210 MB into the
`api_models` volume; skipped later), seeds the demo tenant when
`SEED_DEMO=true`, then starts Uvicorn. Uploads and recordings live in the
`api_storage` volume. `docker compose down -v` deletes the database, uploads,
recordings, models and the frontend dependency cache.

To move viva transcription out of the API request, start the optional worker
too: `JOB_MODE=queue docker compose --profile queue up --build`. It uses the
same image, database and recording volume as the API (ADR 0005). Run more
copies with `--scale worker=3`.

The video viva needs camera access, which browsers only allow on `https://`
or `http://localhost`. Use <http://localhost:5173>, not a LAN IP.

### Without Docker

Requires PostgreSQL 16+ with pgvector, Python 3.12+, Node 22+.

```sh
python -m venv .venv && source .venv/bin/activate
pip install -e "apps/api[dev,media]"
export DATABASE_URL=postgresql+psycopg://alita:alita_local_dev@127.0.0.1:5432/alita
export STORAGE_DIR=$PWD/.storage MODEL_DIR=$PWD/.models
(cd apps/api && alembic -c alembic.ini upgrade head && python -m alita.media.fetch_models && python -m alita.seed)
(cd apps/api && uvicorn alita.main:app --port 8000 --reload) &
npm ci && npm run dev --workspace @alita/web
# Optional: process viva answers in the background instead of in the request
# (export JOB_MODE=queue for both the API and the worker).
(cd apps/api && JOB_MODE=queue python -m alita.worker) &
```

### Institution sign-in (OpenID Connect)

People on an institution's roster can sign in with their institution account
(Google Workspace, Microsoft Entra ID, Okta, Keycloak or any OpenID Connect
provider) from **Sign in with your institution** on the login page. Sign-in
never creates accounts: it links to someone already imported or added, whose
verified email is in the provider's domains. After the first sign-in it
follows the provider's stable subject, and any unused setup link for that
person stops working.

Because whoever controls a provider can sign in as anyone on that roster,
providers are added by the platform operator after checking with the
institution's IT team:

1. Register Alita with the provider as a web application (confidential
   client) with the redirect URI `${WEB_BASE_URL}/api/v1/auth/oidc/callback`
   (or set `OIDC_REDIRECT_URI`), scopes `openid email profile`.
2. Put the client secret in the API's environment under a name of your
   choice, for example `OIDC_DIM_GOOGLE_SECRET`. The secret is never stored
   in the database.
3. Add the provider:

```sh
cd apps/api
python -m alita.sso add --institution dim --slug dim-google \
  --name "DIM Google Workspace" --issuer https://accounts.google.com \
  --client-id 1234.apps.googleusercontent.com \
  --secret-env OIDC_DIM_GOOGLE_SECRET --domains dim.edu
python -m alita.sso list            # enable / disable <slug> also work
```

To require institution sign-in instead of passwords (SSO only) for an
institution, the operator runs:

```sh
python -m alita.sso policy dim --sso-only on    # off to undo; no flag shows it
```

From then on, people at that institution whose email domain belongs to one of
its enabled providers can't sign in there with a password and get no setup
links; their unused setup links are revoked and their open sessions there end.
The login page tells them to use **Sign in with your institution**. It gives
that same answer for every email in the domain, whatever the password, so it
reveals neither accounts nor passwords. People with other email domains (for
example visiting faculty) keep passwords. Someone who also belongs to another
institution that allows passwords can still sign in there. Admins see the
policy on **Import roster** but can't change it: whoever controls the policy
controls access. The break-glass is the operator: turning the policy off, or
disabling the provider, lets people with a password sign in again, since
passwords are never deleted. Every change and every refused password sign-in
is in the audit trail.

Each email domain belongs to one provider. Add `--trust-email` only for an
issuer that belongs to a single organisation and leaves out the
`email_verified` claim (a single-tenant Microsoft Entra issuer such as
`https://login.microsoftonline.com/<tenant-id>/v2.0`). Providers must use
HTTPS; `OIDC_ALLOW_HTTP=true` (ignored when `ALITA_ENV=production`) and
`--allow-http` exist only for a local test provider.

### Two-step sign-in

Password sign-in can ask for a second step: a 6-digit code from an
authenticator app (Google Authenticator, Microsoft Authenticator, 1Password
and others; TOTP, SHA-1, 30 seconds). It is **required for anyone with an
institution-wide permission** (institution admins): after a correct password
an admin without an app gets no session, only a 15-minute setup step that
can do nothing but set up the app and then opens the session. Everyone else
can turn it on under **Two-step sign-in** in the sidebar. A code is accepted
once (replays inside its 30 seconds are refused), wrong codes count in the
login throttle, and each person gets 10 one-time recovery codes. Moving to a
new phone needs a current code (or a recovery code) and keeps the old app
working, and required, until a code from the new one is confirmed; an
unconfirmed new phone expires after 15 minutes and can be cancelled. People
who sign in through their institution's OpenID Connect provider skip it;
their provider decides on extra factors.

**Demo mode.** Outside production (`ALITA_ENV` is not `production`), the
seeded demo accounts in `alita/demo/__init__.py` skip the required step, so
the one-click demo buttons work without an authenticator app or
`MFA_SECRET_KEY`. They can still turn it on by choice. Set
`DEMO_REQUIRE_TWO_STEP=true` to show the admin's setup step in a demo. Any
other admin still needs it, and production ignores both: the seed refuses to
run there, admins must use two-step sign-in, and the API refuses to start
without `MFA_SECRET_KEY`.

Set `MFA_SECRET_KEY` so the stored secrets are encrypted (AES-256-GCM from
the `cryptography` package, bound to the person's user id). It must be the
base64 of exactly 32 random bytes, kept out of the repository and the
database. Generate one with:

```bash
python -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"
```

The API refuses to start with a malformed key, or with no key when
`ALITA_ENV=production`. In development without a key the secrets are stored
readable (`plain$`) and the API logs `mfa_secret_key_missing`; they are
encrypted the next time they are used once a key is set. Changing or losing
the key makes everyone sign in with a recovery code and set up their app
again.

### Demo accounts

All seeded accounts use the password **`alita-demo`** (fictional local demo
data; override it with `DEMO_PASSWORD` before seeding). The sign-in page has
one-click buttons for the first three.

| Role              | Email                                              | Notes                                                                                                                                                                       |
| ----------------- | -------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Faculty           | `ananya.rao@dim.edu`                               | Teaches SM-401 Strategic Management                                                                                                                                         |
| Student           | `aarav@dim.edu`                                    | Nothing submitted yet: use for the full student journey                                                                                                                     |
| Institution admin | `admin@dim.edu`                                    | Analytics, audit trail, AoL. Signs in with the password alone in a local demo (see Two-step sign-in).                                                                       |
| Faculty           | `vikram.iyer@dim.edu`                              | Teaches MR-402 (has a draft SIP assessment)                                                                                                                                 |
| Students          | `diya@`, `kabir@`, `meera@`, `rohan@dim.edu`       | Kabir: strong report and viva. Meera: generic report and thin viva (high risk). Rohan: viva pending. Seeded vivas are scripted text, labelled "seeded demo · no recording". |
| Other tenant      | `faculty@northfield.edu`, `student@northfield.edu` | Separate institution, used to show and test isolation                                                                                                                       |

Sample uploads (fictional) are in [`samples/`](samples/) as PDF, DOCX and PPTX.

### Happy-path walkthrough

1. Sign in as **Prof. Ananya Rao**, then go to **New assessment**. Pick a type (the MBA rubric template follows the type), adjust weights, then **Create & publish**.
2. Sign in as **Aarav Sharma**, open the assessment, upload `samples/term-project-kulhad.pdf`, then **Start video viva**. Turn on the camera and mic, run the mic test, tick consent, then **Record answer** for each question. Try a vague answer to see the follow-up probe.
3. Sign in as Prof. Rao again, open the assessment, then **Review**. On the **Video viva** tab, play each answer next to its timed transcript and analysis; check the cited evidence and integrity signals. Override a criterion (a reason is required), add feedback, then **Release result**.
4. Sign in as Aarav to see the official result. Sign in as **Dr. Kavita Nair** for analytics and the audit trail.

`e2e/happy_path.py` automates this in a real headless Chrome and saves
screenshots. A server has no camera or person, so the run uses honest
fixtures: Chrome's synthetic camera pattern for video, and answers spoken by
the local Piper voice for audio, which the real faster-whisper engine then
transcribes. Because the synthetic camera shows no face, the face-presence
signal correctly flags every e2e answer.

```sh
pip install playwright piper-tts
python e2e/make_voice_fixtures.py --voice $MODEL_DIR/piper/en_US-lessac-medium.onnx
python e2e/happy_path.py --chrome /path/to/chrome --out ../alita-demo
```

### Database row-level security (optional)

Every query is already filtered by institution in application code. You can
also have PostgreSQL enforce it, so a query that forgets the filter still
returns only the signed-in institution's rows and can't write another's.
It is off by default; nothing changes until you do both steps below.

Migration `0010_row_level_security` turns on row-level security for every
table with an `institution_id` and creates the role `alita_app` (no login, no
password) if the migrating role may create roles. `alita_app` owns nothing
and can't change the schema; it may only add and read audit and other
evidence rows, only read sign-in providers, and only change its own
institution's settings. The table owner, which runs migrations, is not
affected.

1. Give the role a login (or make your own login role a member of it):

   ```sql
   ALTER ROLE alita_app WITH LOGIN PASSWORD 'choose-a-strong-one';
   ```

   If the migration said it could not create the role, create it as an
   administrator with
   `CREATE ROLE alita_app NOLOGIN NOSUPERUSER NOBYPASSRLS;` and run
   `alembic downgrade 0009_background_jobs && alembic upgrade head` to grant it
   its privileges.

2. Run the API as that role with the tenant context switched on, and keep
   the owner's URL for migrations, the demo seed and `python -m alita.sso`:

   ```sh
   DB_RLS=true
   DATABASE_URL=postgresql+psycopg://alita_app:...@db:5432/alita
   MIGRATION_DATABASE_URL=postgresql+psycopg://alita:...@db:5432/alita
   ```

   The container's `start.sh` uses `MIGRATION_DATABASE_URL` for migrations
   and the seed when it is set. With Docker Compose, put `DB_RLS=true` and
   `API_DATABASE_URL` (the `alita_app` URL) in `.env` instead (see
   `.env.example`): migrations and the seed keep the owner's `DATABASE_URL`,
   and the API and worker switch to `API_DATABASE_URL`. Run `python -m alita.sso` with
   `DATABASE_URL` set to the owner's URL; `alita_app` can't change providers.

3. If you use the background worker (`JOB_MODE=queue`), run it the same way
   as the API: `DB_RLS=true` and `DATABASE_URL` for `alita_app`, never the
   owner. Docker Compose's `worker` service takes the same `DB_RLS` and
   `API_DATABASE_URL` from `.env`. The worker claims each job through a
   narrow database function that returns only the job's id and institution,
   then works on that one institution's rows only. Without `DB_RLS=true`
   the worker still scopes each job, but run both together anyway so its
   startup check runs.

At startup the API and the worker log `rls_enforced`, or `rls_not_enforced` with the
reason (for example, connected as a superuser or as the table owner, who
bypass row-level security). Set both steps together: `DB_RLS=true` while
connected as the owner enforces nothing, and connecting as `alita_app`
without `DB_RLS=true` shows no data at all.

### Recording retention

Viva recordings are kept until an institution admin sets a retention period
(overview page, "Recording retention"; between 30 and 3650 days after the
result is released). Schedule the purge once a day with the API's
`DATABASE_URL` (as `alita_app` when row-level security is on):

```sh
python -m alita.retention purge --dry-run   # what would be deleted
python -m alita.retention purge             # delete it
```

A recording is due at the shorter of the current policy and the period in
the notice the student agreed to at consent ("keep" sets no limit), so a
student told "deleted 365 days after your result is released" is not kept
longer if the policy later grows or is removed. A malformed stored notice is
ignored. It reads the institution list from the global directory, then works
on one institution at a time with that institution bound. It needs the same
`STORAGE_DIR` as the API. Re-running it is safe; a file that is already
missing is recorded as such.

## Quality checks

```sh
npm ci && npm run check                       # eslint, prettier, tsc, vitest, build
pip install -e "apps/api[dev]"
ruff check apps/api/src apps/api/tests
ruff format --check apps/api/src apps/api/tests
(cd apps/api && mypy src)                      # strict config lives in apps/api
pytest apps/api/tests                          # API flow, video viva, isolation, auth, engine
# Optional, on an empty Postgres DB: the tenant keys and row-level security
# through the real migrations, and concurrent job-queue workers never
# claiming the same job (the role needs CREATEROLE or superuser)
ALITA_TEST_PG_URL=postgresql+psycopg://alita:alita_local_dev@127.0.0.1:5432/alita_test \
  pytest apps/api/tests/test_tenancy_postgres.py apps/api/tests/test_rls_postgres.py \
  apps/api/tests/test_jobs_postgres.py
# Optional: the whole API suite (worker included) on Postgres, with the API
# and the worker acting as alita_app
ALITA_TEST_RLS_PG_URL=postgresql+psycopg://alita:...@127.0.0.1:5432/alita_rls \
  pytest apps/api/tests
```

Backend tests run against SQLite so CI needs no database, and inject a fake
speech engine so they need no models. Recording-signal tests (speech energy,
face presence on a public-domain NASA portrait) run when the `media` extra is
installed and are skipped otherwise. The Alembic migrations are verified
against PostgreSQL 16 with pgvector.

## Not production-ready yet

This is a credible MVP, not a production deployment. Known gaps:

- **SSO:** institution sign-in with OpenID Connect works for people already on the roster (see [Institution sign-in](#institution-sign-in-openid-connect)). It has been tested against a local test provider, not yet against Google Workspace or Microsoft Entra themselves. No SAML, no self-service password reset. Institutions can require SSO instead of passwords for their email domains, but only the platform operator can switch that on or off, and there is no admin screen for it; it does not cover people whose email is on another domain. Providers are added by the platform operator from the command line, not by institution admins. Imported accounts also get a setup link that the admin copies and sends; Alita does not email it yet. An email that already has an account at another institution can't be imported (emails are global and login picks one institution), and the import error tells that admin the email is in use elsewhere.
- **Two-step sign-in:** TOTP only (no WebAuthn or passkeys, no SMS). The setup page shows the key and the `otpauth://` link but no QR code (that needs a library). The TOTP secrets are encrypted with AES-256-GCM under `MFA_SECRET_KEY`, an environment variable, not a KMS or HSM: anyone with both the database and the key can read them, there is no key rotation, and losing the key means everyone re-enrols with a recovery code. Production refuses to start without the key; development without it stores them readable. It is enforced at sign-in, so a session opened before an admin had a factor stays valid until it expires (`SESSION_TTL_HOURS`). There is no admin or operator reset for a person who loses both the phone and every recovery code, and no "remember this device". First-use enrolment trusts whoever holds the password, and turning it on from a session does not ask for the password again.
- **RLS:** tenant isolation is enforced in application code and covered by tests. Composite tenant foreign keys make the database refuse any row that points at another institution's record. PostgreSQL row-level security with the least-privilege role `alita_app` is built but opt-in (see [Database row-level security](#database-row-level-security-optional)); CI runs on SQLite, so the policies are only tested when a PostgreSQL URL is given. It guards against application bugs, not against SQL injection or a compromised API process, which could set the tenant setting itself. The global `users` and `login_attempts` tables are not covered. The background worker also runs as `alita_app`: two narrow `SECURITY DEFINER` functions let it claim a job and find abandoned ones across institutions, and everything else it does is scoped to the job's institution.
- **Accommodations:** viva accommodations cover answer time and typed answers only. There is no extra time for the submission deadline, no accommodation for the number of questions, no bulk import (for example from a disability office list) and no expiry date. The student sees them on the assessment page and in the viva, but is not notified when they change. Changing one mid-viva applies to the next answer.
- **Storage:** files go to local disk behind an `ObjectStore` interface. S3-compatible storage, signed URLs and malware scanning are not built. Only viva recordings have a deletion schedule; uploaded documents, examiner voice files and backups have none. Scanned PDFs need OCR, which is not supported yet.
- **Rubric-aware viva:** a criterion's question is matched to the submission by keywords from its name, description and signals, so a criterion described in very different words from the report gets the generic "point me to where your work shows this" question.
- **AI:** the default engine is heuristic. LLM scoring is optional, only for self-hosted endpoints, and has not been calibrated against faculty marks. The AI agreement report now measures agreement on whatever decisions exist, but the demo seed has none and no calibration set of about 100 faculty-graded projects has been collected yet. The main agreement figures are measured against marks faculty gave with the AI's marks in view, so they can be inflated by anchoring. A blind calibration path is built, but Alita cannot know whether someone opened a submission's review page before it joined a calibration set, and the assessment's roster still shows the AI total of submissions outside the set. Calibration items cannot be removed from a set (they are append-only by trigger; removal needs a migration), and blind marking shows the viva transcript but not the recordings. No embeddings or RAG yet (pgvector is installed but unused). The gap-by-group view only compares groups Alita already records (section, viva answer mode, viva accommodation), measures against decisions made with the AI's marks in view, hides groups below 5 students only within one view (comparing filtered views could still narrow a small group down), and has no significance test or alert.
- **Video viva:** recorded, turn-by-turn, not a live two-way call (LiveKit stays deferred, see ADR 0004). No identity verification (face matching against an ID photo) and no proctoring score. Face presence uses a classic Haar detector that misses side profiles and poor lighting, so it is a prompt to watch the clip, not evidence. STT is English-only (`base.en`); Hinglish and strong accents will transcribe less accurately. Recording retention is per institution and runs only when the operator schedules `python -m alita.retention purge` (there is no built-in scheduler or worker job for it yet); a student's erasure request, legal holds and appeals do not exist yet, so nothing can stop a due recording from being deleted except an unreleased result. Transcription runs inline by default; the optional PostgreSQL-backed worker queue (`JOB_MODE=queue`) has retries and stale-job recovery but no metrics, priorities or per-institution fairness yet, and old job rows are never purged. In the viva review, flags carry a time in the clip for the check code (the start) and, for clips analysed from this release on, the longest stretch with no speech, no face or a still picture (older clips keep only the start of the longest stretch without a face). No speech points at the longest silent stretch only when the audio energy check found almost no speech; when speech-to-text heard no words in a clip with sound, it opens the answer from the start. Face and still-picture stretches end no later than the video itself, and frames are sampled about once a second for up to the answer's own time limit (longer with extra time); a stretch still open where sampling stopped shows only its start. Long gap, typed answers and refused clips open the answer from the start. The review queue still builds its list with a few queries per submission, which is fine for a course but not tuned for thousands of open submissions.
- **Assurance of learning:** goal attainment uses rubric marks only (direct measures); there are no indirect measures (surveys), no closing-the-loop action log, no per-programme goal sets and no small-group suppression in the CSV, so a course with one or two students can be traced back by someone who knows the class list.
- **Platform:** no billing or plan limits, no LMS (Moodle/Canvas) or SIS integration, document ingestion and evaluation of a re-run still run inline (only viva answers, and the evaluation after the last one, use the optional job queue), and rate limiting is in-memory.
- **Compliance:** the viva records explicit consent to video recording, and institutions can set a recording retention period, and the consent step states how long recordings are kept, but full DPDP/GDPR consent management (notices in other languages, withdrawing consent), erasure requests, retention for other personal data, data-residency controls and a DPIA are still to do. Video of faces is biometric-adjacent personal data; treat it that way before any pilot.

## Project documentation

- [Product brief](PRODUCT.md)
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
- [Working on Alita with Claude Code](CLAUDE.md): project rules, plus agents
  and skills in `.claude/` for checks, new tenant tables, local demo,
  security and migration review, and product questions
- [Architecture decision records](docs/adr/)
