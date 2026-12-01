# ALITA product brief

_Owner: product. Status: MVP vertical slice (branch `feat/mba-saas-mvp`). This
brief separates what is decided from what is a hypothesis._

## Problem

Business schools assess a large share of credit through projects: term
projects, capstones, summer internship projects (SIP), live cases and
dissertations. Three things go wrong:

1. **Ownership is unverifiable.** With generative AI, a polished report no
   longer shows the student did the thinking. A live viva is the traditional
   check, but faculty can't run a 20-minute viva for 300+ students per term.
2. **Grading is slow and inconsistent.** Different sections and evaluators
   apply the same rubric differently, and students dispute marks they can't
   trace to evidence.
3. **Programme offices have no visibility.** Accreditation (AACSB / EQUIS / NBA)
   asks for assurance-of-learning evidence, which is usually assembled by hand
   from spreadsheets.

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

1. **Viva-verified ownership is the core.** The viva is generated from the
   student's own claims ("You state that 41% would switch: where does that
   come from?"). It adapts: a thin answer gets a probe, a strong one gets a
   harder variant. An ownership criterion is scored mainly from the viva.
   Generic graders only read the document.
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
   unsourced figures, thin or ungrounded viva answers, and answers read off the
   report. These are always labelled "signals for human review" and never
   called a misconduct finding.
6. **Zero-cost, zero-egress default.** The default engine is deterministic and
   offline, so pilots need no data-processing agreement with an AI vendor. A
   self-hosted LLM is opt-in.

## MVP scope (this branch) and what comes later

**In the MVP:** multi-tenant data model, local auth with secure sessions,
permission-code authorisation, faculty assessment creation from MBA templates,
immutable rubric versions, PDF/DOCX/PPTX/MD upload with provenance-preserving
extraction, a project profile, evidence-cited evaluation, an adaptive text viva,
integrity signals, faculty override and release, student result view, admin
analytics and audit trail, demo seed, and API, isolation, engine and browser
happy-path tests.

**Deliberately deferred:** SSO, RLS hardening, object storage and malware
scanning, voice viva, LMS integration, billing, OCR, and LLM calibration.
See the next priorities below.

## Key product decisions

- **The AI recommendation is hidden from students until release.** This
  avoids anchoring and disputes over a draft.
- **A viva is required by default.** Releasing without one needs an explicit,
  audited confirmation, for genuine exceptions such as medical cases.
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
| H2: Usage add-on      | Per evaluated submission with viva (e.g. ₹100–250) for electives and executive programmes                        | Low-friction entry for single courses and EMBA                                               |
| H3: Free pilot        | One course for one term, free, with an override-rate and time-saved report                                       | Faculty trust has to be earned on real marks before a Dean buys                              |
| H4: Premium tier      | SSO, data residency, LMS integration, accreditation (AoL) exports, self-hosted LLM support                       | These are what IT, accreditation and DPO stakeholders ask for                                |

Validate with 5–8 programme-chair interviews and two pilots. Measure faculty
hours saved per submission, override rate, viva completion, and student
dispute rate.

## Risks and mitigations

| Risk                                                                                | Mitigation                                                                                                                                                                                 |
| ----------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **Academic integrity:** false positives harm students. Students game the viva.      | Signals only, never verdicts. Human release is required. Viva questions come from the student's own claims, so they are hard to pre-script. Next: identity check and live-viva escalation. |
| **Faculty trust:** "a black box graded my students".                                | Cited evidence on every mark, deterministic default engine, mandatory override reasons, override-rate dashboard, and a calibration study before any LLM scoring.                           |
| **Data protection (India DPDP Act 2023, GDPR for international students/partners)** | Tenant isolation, offline default engine (no third-party processors), audit trail, minimal PII. To do: consent notices, retention/deletion, in-region hosting, DPIA, DPA templates.        |
| **Model bias / language fluency bias** against non-native English speakers          | Specificity is scored on content (figures, grounding, first-hand process), not polish. Monitor score gaps by cohort. Faculty override is always available.                                 |
| **Adoption:** faculty workload during term, LMS lock-in                             | Start one course per pilot. Next: Moodle/Canvas LTI and bulk roster import.                                                                                                                |
| **Security:** student work is sensitive                                             | HttpOnly sessions, CSRF header, permission codes, cross-tenant tests, append-only evidence tables. Next: RLS, SSO, object storage with signed URLs, malware scanning.                      |

## Next three priorities

1. **Institutional SSO + tenant hardening:** OIDC (Google Workspace /
   Microsoft Entra), bulk roster import, PostgreSQL RLS with a
   least-privilege app role, and composite tenant FKs. This unblocks any real
   pilot with IT sign-off.
2. **Calibrated AI scoring:** add a self-hosted LLM and embeddings (pgvector)
   for retrieval-grounded scoring, then calibrate against about 100
   faculty-graded MBA projects. Ship the LLM path only once agreement with
   faculty beats the heuristic baseline.
3. **Viva at scale and integrity:** voice viva (LiveKit, ADR 0003), a live
   faculty escalation queue for high-risk cases, identity checks, and TA /
   external-examiner roles with assignment-scoped grants.
