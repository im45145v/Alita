# ALITA product brief

_Owner: product. Status: MVP vertical slice (branch `feat/mba-saas-mvp`). This
brief separates what is decided from what is a hypothesis._

## Problem

Business schools assess a large share of credit through projects: term
projects, capstones, summer internship projects (SIP), live cases and
dissertations. Three things go wrong:

1. **Ownership is unverifiable.** With generative AI, a polished report no
   longer shows the student did the thinking. A face-to-face viva is the
   traditional check, but faculty can't run a 20-minute viva for 300+
   students per term, and a typed Q&A proves little: the same AI that wrote
   the report can write the answers.
2. **Grading is slow and inconsistent.** Different sections and evaluators
   apply the same rubric differently, and students dispute marks they can't
   trace to evidence.
3. **Programme offices have no visibility.** Accreditation (AACSB / EQUIS / NBA)
   asks for assurance-of-learning evidence, which is usually assembled by hand
   from spreadsheets. (Started: admins map rubric criteria to programme
   learning goals and get attainment per goal, course and term from released
   results, with a CSV for the accreditation file.)

## Ideal customer profile (ICP)

- **Primary:** Indian MBA / PGP programmes (IIMs, top private B-schools) with
  300–1,000 students per batch, a term system, and heavy project-based
  assessment. The buyer is the Programme Chair or Dean (Academics). Daily
  users are faculty and teaching assistants. The champion is a faculty member
  who already runs vivas and feels the load.
- **Secondary (later):** executive MBA, PGDM colleges preparing for
  accreditation, then engineering and design capstones. The data model is
  domain-neutral (configurable org units and rubric templates), so this needs
  no rewrite.

## Jobs to be done

| Who                | Job                                                                                            |
| ------------------ | ---------------------------------------------------------------------------------------------- |
| Faculty            | "Grade 120 term projects consistently in days, not weeks, and know who actually did the work." |
| Student            | "Know how I'll be assessed, submit easily, defend my work, and get feedback I can act on."     |
| Programme office   | "See cohort quality and integrity risk across sections, and evidence it for accreditation."    |
| Institution IT/DPO | "Keep student data in-region, isolated per institution, and auditable."                        |

## How ALITA is different from a generic "AI grader"

1. **The recorded video viva is the core differentiator.** After submitting,
   each student sits an on-camera viva generated from their own claims ("You
   state that 41% would switch: where does that come from?"). The examiner
   asks on screen and aloud; the student answers on camera in one take, with
   no skipping; the next question adapts to the transcript of what they said
   (a thin answer gets a probe, a strong one a harder variant). Faculty get
   what a real viva gives them, the student's face and voice explaining
   their own work, but **asynchronously, in minutes per student**, with each
   clip next to its transcript and the evidence-cited marks. Text-chat
   "AI vivas" can be answered by another AI; generic graders only read the
   document. An ownership criterion is scored mainly from the viva.
   The viva follows each assessment's own rubric: every criterion the
   teacher gave marks to, custom ones included, gets a question anchored in
   the student's own text, highest marks first, and a creativity criterion
   asks which alternatives were rejected and which idea was the student's
   own. Faculty add the optional "Creativity & original thinking"
   criterion to any rubric in one click and set its marks. No AI-text
   detector is used.
2. **MBA-native rubrics.** Templates for term projects, SIP, live cases and
   dissertations use the language faculty already use: problem definition,
   structuring and frameworks, analysis and use of data, recommendation and
   implementation, communication and storyline, ownership. They recognise MBA
   artefacts such as Porter's Five Forces, PESTEL, STP, unit economics, NPV/IRR,
   sensitivity analysis, survey sample sizes and ₹ crore/lakh figures.
3. **Evidence or it didn't happen.** Every recommended mark links to cited
   passages (page, slide or section) and viva turns. Faculty can jump straight
   to the source.
4. **Recommendation, not grade.** Students never see AI drafts, only the
   result a faculty member released. Overrides need a reason and are audited.
   The override rate is reported as a trust metric.
5. **Integrity signals without accusations.** Boilerplate-language density,
   unsourced figures, thin or ungrounded viva answers, answers read off the
   report, and only the video signals we can actually measure: no speech
   detected, face not visible in most sampled frames, answer typed instead of
   recorded. These are always labelled "signals for human review" and never
   called a misconduct finding. We do not sell a "proctoring score".
6. **Zero-cost, zero-egress default.** The evaluator is deterministic and
   offline; speech-to-text (faster-whisper) and the examiner voice (Piper)
   run on the institution's own server. Student faces and voices never go
   to an AI vendor, so pilots need no data-processing agreement with one,
   and there is no per-minute speech bill. A self-hosted LLM is opt-in.

## MVP scope (this branch) and what comes later

**In the MVP:** multi-tenant data model, local auth with secure sessions,
permission-code authorisation, faculty assessment creation from MBA templates,
immutable rubric versions, PDF/DOCX/PPTX/MD upload with provenance-preserving
extraction, a project profile, evidence-cited evaluation, an **adaptive
recorded video viva** (device check, consent, self-view, recording indicator,
time cap, local speech-to-text and examiner voice, re-record prompt on
silence, labelled typed fallback), faculty playback beside transcript and
evidence, measured integrity signals, server-side anti-cheat checks (per-question spoken check code, question-window timing, container probe, replay and copy detection, optional video-only mode; see `docs/security/cheat-threat-model.md`), faculty override and release, student
result view, admin analytics and audit trail, assurance-of-learning evidence (learning goals mapped to rubric criteria, attainment per goal, course and term from released results, CSV export), demo seed, and API, video viva,
isolation, engine and real-browser happy-path tests.

**Deliberately deferred:** a live two-way video call with an AI examiner
(LiveKit), identity verification against an ID photo, multilingual /
Hinglish STT, SSO, RLS hardening, object storage and malware scanning,
LMS integration,
billing, OCR, and LLM calibration. See the next priorities below.

### Why recorded turn-by-turn, not a live call (yet)

A recorded viva (question → one-take answer → next question) gives faculty
the evidence they need, works on weak campus Wi-Fi and hostel laptops,
needs no real-time media server, and runs on free local engines. A live
duplex call adds latency-sensitive infrastructure (TURN, SFU, streaming STT
and TTS) and cost, for an experience students and faculty have not asked for
yet. We keep the interview state machine engine-agnostic so a live mode can
reuse it (ADR 0004).

## Key product decisions

- **The AI recommendation is hidden from students until release.** This
  avoids anchoring and disputes over a draft.
- **A video viva is required by default.** Releasing without one needs an
  explicit, audited confirmation, for genuine exceptions such as medical
  cases. Students cannot skip questions; leaving resumes at the same one.
- **One take per answer.** There is no "re-record" button, as in a real
  viva. The only exception is a recording with no detectable speech, which
  gets one re-record prompt (audited) before it is accepted and flagged.
- **The typed fallback never blocks a student,** but every typed answer is
  labelled with the student's reason and raised as a signal to faculty.
- **Recordings are visible to the student and their course faculty only.**
  Institution admins see analytics, not faces. Every faculty playback is
  audited.
- **Explicit consent before the first recording,** stored on the interview,
  after a notice from the server that says what is recorded, who can watch it
  and how long the institution keeps it. The notice the student agreed to is
  stored with the consent and shown to faculty; a later change of policy does
  not rewrite it, and the purge never keeps a recording longer than the
  notice said (the shorter of the current policy and the agreed period
  applies).
- **Resubmission creates a new version and resets the viva.** Ownership must be
  shown for the work actually graded. Released results are final.
- **Faculty decide on integrity.** Signals never lower marks automatically.
- **Absolute grade bands for now (A+ ≥ 85 … F < 35).** Relative grading
  (common at IIMs) is a configurable policy on the roadmap.
- **One evaluator per course in the MVP.** TA and external-examiner roles
  (assignment-scoped, time-bound grants) come next.

## Pricing and packaging (hypotheses, not validated)

| Hypothesis            | Shape                                                                                                            | Why we think so                                                                              |
| --------------------- | ---------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| H1: Programme licence | Annual per-programme licence by batch size (e.g. ₹6–12 lakh/yr for ~300–600 PGP students), unlimited assessments | Matches how Indian B-schools buy (annual budgets, per programme). Predictable for the buyer. |
| H2: Usage add-on      | Per evaluated submission with video viva (e.g. ₹100–250) for electives and executive programmes                  | Low-friction entry for single courses and EMBA. Local STT keeps marginal cost near zero.     |
| H3: Free pilot        | One course for one term, free, with an override-rate and time-saved report                                       | Faculty trust has to be earned on real marks before a Dean buys                              |
| H4: Premium tier      | SSO, data residency, LMS integration, accreditation (AoL) exports, self-hosted LLM support                       | These are what IT, accreditation and DPO stakeholders ask for                                |

Validate with 5–8 programme-chair interviews and two pilots. Measure faculty
hours saved per submission (target: under 5 minutes of faculty time per
video viva reviewed), override rate, viva completion rate, typed-fallback
rate, and student dispute rate.

## Risks and mitigations

| Risk                                                                                                                         | Mitigation                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| ---------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Academic integrity:** false positives harm students. Students game the viva (someone else answers, reading from a script). | Signals only, never verdicts. Human release is required. Questions come from the student's own claims and adapt to their spoken answer, so they are hard to pre-script; faculty see the face and hear the voice. Face-presence uses a basic detector and is labelled as such. Next: ID-photo match (with consent) and live-viva escalation.                                                                                                                                                                                                                                                    |
| **Video privacy:** recordings of faces and voices are sensitive personal data under DPDP.                                    | Explicit consent, institution-scoped storage, student + course faculty access only, audited playback, no third-party processing. Per-institution retention period (default keep, minimum 30 days after release) with a scheduled, audited purge that keeps transcripts and never deletes a recording of an unreleased result. A retention notice at consent (days or keep, from the institution's policy), stored with the consent; the purge applies the shorter of the current policy and the agreed period. To do: erasure requests, legal hold and appeal holds, encryption at rest, DPIA. |
| **Access and equity:** no camera, shared hostel rooms, poor connectivity, disability.                                        | One answer uploads at a time (resilient on weak networks), labelled typed fallback with a reason, faculty can waive the viva with an audited confirmation. Course staff set per-student viva accommodations (1.25x to 2x answer time, typed answers allowed without a reason or a signal, staff-only note); the server applies them and faculty see "accommodation applied" instead of a flag. Next: deadline extensions and bulk import from a disability office list.                                                                                                                        |
| **Faculty trust:** "a black box graded my students".                                                                         | Cited evidence on every mark, deterministic default engine, mandatory override reasons, override-rate dashboard, and a calibration study before any LLM scoring.                                                                                                                                                                                                                                                                                                                                                                                                                               |
| **Data protection (India DPDP Act 2023, GDPR for international students/partners)**                                          | Tenant isolation, offline default engine (no third-party processors), audit trail, minimal PII. Recording retention and deletion per institution. Recording notice at viva consent. To do: consent notices for other processing, retention of other personal data (documents, accounts, backups), erasure requests, in-region hosting, DPIA, DPA templates.                                                                                                                                                                                                                                    |
| **Model bias / language and accent bias** against non-native English speakers                                                | Specificity is scored on content (figures, grounding, first-hand process), not polish or accent. Faculty can always watch the original clip when a transcript looks wrong. Started: the AI agreement report shows the AI's score gap from faculty by course section, viva answer mode and viva accommodation, hiding groups under 5 students (a prompt to look closer, not proof of bias). Next: multilingual Whisper model, and alerts or significance tests on the gaps.                                                                                                                     |
| **Adoption:** faculty workload during term, LMS lock-in                                                                      | Start one course per pilot. CSV roster import with one-time setup links. Next: Moodle/Canvas LTI.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| **Security:** student work is sensitive                                                                                      | HttpOnly sessions, CSRF header, permission codes, cross-tenant tests, append-only evidence tables, OIDC sign-in, composite tenant keys, opt-in PostgreSQL row-level security with a least-privilege role, two-step sign-in required for admins. Next: object storage with signed URLs, malware scanning.                                                                                                                                                                                                                                                                                       |

## Next three priorities

1. **Institutional SSO + tenant hardening:** switching row-level security
   on in the pilot deployment. This unblocks any real pilot with IT sign-off.
   (Done: CSV roster import with setup links, composite tenant foreign keys,
   OIDC sign-in for rostered people with Google Workspace, Microsoft Entra or
   any OpenID Connect provider, an SSO-only option per institution set by
   the platform operator, opt-in PostgreSQL row-level security with the
   least-privilege role `alita_app`, which the background worker also runs
   as, one institution per job, and two-step sign-in with an authenticator
   app, required for institution admins on password sign-in, with recovery
   codes and a phone move that keeps the old app in force until the new one
   is confirmed. Still to do for MFA: passkeys, a QR code on the setup page,
   and an operator reset for a lost phone.)
2. **Calibrated AI scoring:** add a self-hosted LLM and embeddings (pgvector)
   for retrieval-grounded scoring, then calibrate against about 100
   faculty-graded MBA projects. Ship the LLM path only once agreement with
   faculty beats the heuristic baseline. (Done: the "AI agreement" report
   measures that agreement per criterion and per engine, including weighted
   kappa, from the decisions faculty already record. A blind calibration
   set is built: faculty mark sampled submissions without the AI's marks in
   view, and the report shows agreement with those blind marks beside the
   usual figures, so the anchoring gap is visible; screens hold back the
   AI's marks and cohort averages from anyone who can still mark an item blind.
   Still to do: collect the
   faculty-graded calibration data itself.)
3. **Video viva at scale:** (Done: an optional background worker on a
   PostgreSQL job queue transcribes and checks answers outside the upload
   request, with retries, ADR 0005. A faculty review queue with viva flag
   counts and a "most viva flags first" order, and a review panel with 1x to
   2x playback, keyboard shortcuts and jump-to-flag, to the moment in the clip
   where the signal has one: the check code, and the longest stretch with no
   speech, no face or a still picture, shown as a range. Recording retention
   policies and a scheduled purge are built.) Next: a multilingual Whisper
   model, an ID-photo check at viva start (consented), and a live
   escalation slot for high-risk cases. A live AI examiner call (LiveKit,
   self-hosted) only if pilots ask for it.
