"""Domain services: access rules, ingestion, evaluation, viva, release."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from fastapi import HTTPException, status
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from alita import audit
from alita.accommodations import typed_by_accommodation
from alita.ai.heuristic import ChunkIn, CriterionIn, TurnIn
from alita.ai.provider import AIEngine
from alita.ai.templates import TEMPLATES
from alita.deps import Principal, not_found
from alita.extraction import (
    ExtractionError,
    build_chunks,
    extract_segments,
    hidden_text_chars,
    suffix_of,
)
from alita.models import (
    Assignment,
    CriterionLearningGoal,
    CriterionRecommendation,
    Document,
    DocumentChunk,
    EvaluationRun,
    Interview,
    InterviewTurn,
    LearningGoal,
    OrgUnit,
    Result,
    RubricCriterion,
    RubricVersion,
    ScoreDecision,
    Submission,
    SubmissionVersion,
    UnitMembership,
    User,
)
from alita.permissions import Perm
from alita.storage import ObjectStore
from alita.viva_checks import new_check_code

Viewer = Literal["student", "faculty", "admin"]


def now() -> datetime:
    return datetime.now(UTC)


# ---------------------------------------------------------------------------
# access


def course_ids_for(db: Session, principal: Principal, role: str) -> set[uuid.UUID]:
    return set(
        db.scalars(
            select(UnitMembership.unit_id).where(
                UnitMembership.institution_id == principal.institution_id,
                UnitMembership.user_id == principal.user_id,
                UnitMembership.role == role,
            )
        )
    )


def get_course(db: Session, principal: Principal, course_id: uuid.UUID) -> OrgUnit:
    course = db.get(OrgUnit, course_id)
    if course is None or course.institution_id != principal.institution_id:
        raise not_found()
    return course


def assignment_viewer(
    db: Session, principal: Principal, assignment: Assignment
) -> Viewer | None:
    if assignment.institution_id != principal.institution_id:
        return None
    if principal.can(Perm.ASSIGNMENT_MANAGE) and assignment.course_id in course_ids_for(
        db, principal, "faculty"
    ):
        return "faculty"
    if principal.can(Perm.ASSIGNMENT_VIEW_ALL):
        return "admin"
    if (
        principal.can(Perm.ASSIGNMENT_VIEW_ENROLLED)
        and assignment.status in {"published", "closed"}
        and assignment.course_id in course_ids_for(db, principal, "student")
    ):
        return "student"
    return None


def load_assignment(
    db: Session, principal: Principal, assignment_id: uuid.UUID
) -> tuple[Assignment, Viewer]:
    assignment = db.get(Assignment, assignment_id)
    viewer = assignment_viewer(db, principal, assignment) if assignment else None
    if assignment is None or viewer is None:
        raise not_found()
    return assignment, viewer


def require_faculty(viewer: Viewer) -> None:
    if viewer != "faculty":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Course faculty only")


def load_submission(
    db: Session, principal: Principal, submission_id: uuid.UUID
) -> tuple[Submission, Assignment, Viewer]:
    submission = db.get(Submission, submission_id)
    if submission is None or submission.institution_id != principal.institution_id:
        raise not_found()
    assignment = db.get(Assignment, submission.assignment_id)
    assert assignment is not None
    viewer = assignment_viewer(db, principal, assignment)
    if viewer is None:
        raise not_found()
    if viewer == "student" and submission.student_id != principal.user_id:
        # Students can never see another student's work.
        raise not_found()
    return submission, assignment, viewer


# ---------------------------------------------------------------------------
# rubrics


def latest_rubric(
    db: Session, assignment_id: uuid.UUID, published_only: bool = False
) -> RubricVersion | None:
    stmt = select(RubricVersion).where(RubricVersion.assignment_id == assignment_id)
    if published_only:
        stmt = stmt.where(RubricVersion.status == "published")
    return db.scalar(stmt.order_by(RubricVersion.version.desc()).limit(1))


def rubric_criteria(db: Session, rubric_id: uuid.UUID) -> list[RubricCriterion]:
    return list(
        db.scalars(
            select(RubricCriterion)
            .where(RubricCriterion.rubric_version_id == rubric_id)
            .order_by(RubricCriterion.ordinal)
        )
    )


def template_criteria(code: str) -> list[dict[str, Any]]:
    template = TEMPLATES.get(code)
    if template is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown template")
    return [dict(c) for c in template["criteria"]]


def write_rubric(
    db: Session,
    principal: Principal,
    assignment: Assignment,
    criteria: list[dict[str, Any]],
    template_code: str | None,
) -> RubricVersion:
    current = latest_rubric(db, assignment.id)
    # Learning-goal mappings follow a criterion into the new draft when its
    # key and name are unchanged (reporting metadata, never part of the hash).
    carried = goal_mappings_by_criterion(db, current) if current else {}
    if current is not None and current.status == "draft":
        rubric = current
        old_criteria = rubric_criteria(db, rubric.id)
        # Delete the draft's mappings first: on PostgreSQL the composite
        # tenant key (no ON DELETE action) refuses the criterion delete
        # before the single-column key's cascade can remove them.
        if old_criteria:
            db.execute(
                delete(CriterionLearningGoal).where(
                    CriterionLearningGoal.institution_id == principal.institution_id,
                    CriterionLearningGoal.criterion_id.in_(
                        [c.id for c in old_criteria]
                    ),
                )
            )
        for old in old_criteria:
            db.delete(old)
        db.flush()
        rubric.template_code = template_code or rubric.template_code
    else:
        # Published versions are immutable: changes create a new version.
        rubric = RubricVersion(
            institution_id=principal.institution_id,
            assignment_id=assignment.id,
            version=(current.version + 1) if current else 1,
            status="draft",
            template_code=template_code,
            created_by=principal.user_id,
        )
        db.add(rubric)
        db.flush()
    created: list[RubricCriterion] = []
    for ordinal, c in enumerate(criteria):
        row = RubricCriterion(
            id=uuid.uuid4(),
            institution_id=principal.institution_id,
            rubric_version_id=rubric.id,
            ordinal=ordinal,
            key=str(c.get("key") or f"custom_{ordinal + 1}")[:60],
            name=str(c["name"])[:200],
            description=str(c.get("description", "")),
            max_marks=float(c["max_marks"]),
            evidence_source=str(c.get("evidence_source", "document")),
            descriptors=dict(c.get("descriptors") or {}),
            signals=list(c.get("signals") or []),
        )
        db.add(row)
        created.append(row)
    db.flush()
    for row in created:
        for goal_id in carried.get((row.key, row.name), ()):
            db.add(
                CriterionLearningGoal(
                    institution_id=principal.institution_id,
                    criterion_id=row.id,
                    goal_id=goal_id,
                    created_by=principal.user_id,
                )
            )
    db.flush()
    return rubric


def goals_for_criteria(
    db: Session, criterion_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[dict[str, str]]]:
    """Active learning goals mapped to each criterion, for display."""
    if not criterion_ids:
        return {}
    rows = db.execute(
        select(CriterionLearningGoal.criterion_id, LearningGoal)
        .join(LearningGoal, LearningGoal.id == CriterionLearningGoal.goal_id)
        .where(
            CriterionLearningGoal.criterion_id.in_(criterion_ids),
            LearningGoal.active.is_(True),
        )
        .order_by(LearningGoal.code)
    ).all()
    out: dict[uuid.UUID, list[dict[str, str]]] = {}
    for criterion_id, goal in rows:
        out.setdefault(criterion_id, []).append(
            {"id": str(goal.id), "code": goal.code, "title": goal.title}
        )
    return out


def goal_mappings_by_criterion(
    db: Session, rubric: RubricVersion
) -> dict[tuple[str, str], list[uuid.UUID]]:
    """Learning goals mapped to each criterion of a rubric, by (key, name)."""
    rows = db.execute(
        select(RubricCriterion.key, RubricCriterion.name, CriterionLearningGoal.goal_id)
        .join(
            CriterionLearningGoal,
            CriterionLearningGoal.criterion_id == RubricCriterion.id,
        )
        .where(RubricCriterion.rubric_version_id == rubric.id)
    ).all()
    mapped: dict[tuple[str, str], list[uuid.UUID]] = {}
    for key, name, goal_id in rows:
        mapped.setdefault((key, name), []).append(goal_id)
    return mapped


def publish_rubric(db: Session, rubric: RubricVersion) -> None:
    criteria = rubric_criteria(db, rubric.id)
    canonical = json.dumps(
        [
            [
                c.key,
                c.name,
                c.description,
                c.max_marks,
                c.evidence_source,
                c.descriptors,
            ]
            for c in criteria
        ],
        sort_keys=True,
    )
    rubric.content_hash = hashlib.sha256(canonical.encode()).hexdigest()
    rubric.status = "published"
    rubric.published_at = now()


def to_criterion_in(c: RubricCriterion) -> CriterionIn:
    return CriterionIn(
        id=str(c.id),
        key=c.key,
        name=c.name,
        description=c.description,
        max_marks=c.max_marks,
        evidence_source=c.evidence_source,
        signals=list(c.signals or []),
    )


# ---------------------------------------------------------------------------
# submissions


@dataclass
class UploadedFile:
    filename: str
    content_type: str
    data: bytes


def current_version(db: Session, submission: Submission) -> SubmissionVersion:
    version = db.scalar(
        select(SubmissionVersion).where(
            SubmissionVersion.submission_id == submission.id,
            SubmissionVersion.version == submission.current_version,
        )
    )
    assert version is not None
    return version


def version_chunks(db: Session, version: SubmissionVersion) -> list[DocumentChunk]:
    return list(
        db.scalars(
            select(DocumentChunk)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(Document.submission_version_id == version.id)
            .order_by(Document.created_at, DocumentChunk.ordinal)
        )
    )


def ingest_submission(
    db: Session,
    principal: Principal,
    assignment: Assignment,
    files: list[UploadedFile],
    note: str,
    store: ObjectStore,
    engine: AIEngine,
    max_bytes: int,
    request_id: str | None,
) -> Submission:
    if assignment.status != "published":
        raise HTTPException(status.HTTP_409_CONFLICT, "Assignment is not open")
    if assignment.due_at is not None:
        due = (
            assignment.due_at
            if assignment.due_at.tzinfo
            else assignment.due_at.replace(tzinfo=UTC)
        )
        if due < now():
            raise HTTPException(status.HTTP_409_CONFLICT, "The deadline has passed")
    if not files or len(files) > 5:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Attach 1–5 files")
    rubric = latest_rubric(db, assignment.id, published_only=True)
    if rubric is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "No published rubric")

    parsed: list[tuple[UploadedFile, str, list[Any]]] = []
    for f in files:
        if len(f.data) > max_bytes:
            raise HTTPException(
                status.HTTP_413_CONTENT_TOO_LARGE,
                f"{f.filename} exceeds the size limit",
            )
        try:
            segments = extract_segments(f.filename, f.data)
        except ExtractionError as exc:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, f"{f.filename}: {exc}"
            ) from exc
        text, chunks = build_chunks(segments)
        if not text.strip():
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"{f.filename}: no readable text "
                "(scanned PDFs need OCR, not yet supported)",
            )
        parsed.append((f, text, chunks))

    submission = db.scalar(
        select(Submission).where(
            Submission.assignment_id == assignment.id,
            Submission.student_id == principal.user_id,
        )
    )
    if submission is not None and submission.status == "released":
        raise HTTPException(status.HTTP_409_CONFLICT, "Result already released")
    if submission is None:
        submission = Submission(
            institution_id=principal.institution_id,
            assignment_id=assignment.id,
            student_id=principal.user_id,
            current_version=1,
            status="processing",
        )
        db.add(submission)
        db.flush()
    else:
        submission.current_version += 1
        submission.status = "processing"
        for interview in db.scalars(
            select(Interview).where(
                Interview.submission_id == submission.id,
                Interview.state.in_(["in_progress", "completed"]),
            )
        ):
            interview.state = "superseded"

    version = SubmissionVersion(
        institution_id=principal.institution_id,
        submission_id=submission.id,
        version=submission.current_version,
        student_note=note[:2000],
        finalized_at=now(),
    )
    db.add(version)
    db.flush()

    for f, text, chunks in parsed:
        document = Document(
            institution_id=principal.institution_id,
            submission_version_id=version.id,
            filename=f.filename[:255],
            content_type=f.content_type[:120],
            size_bytes=len(f.data),
            sha256=hashlib.sha256(f.data).hexdigest(),
            storage_key=store.put(
                principal.institution_id, f.data, suffix_of(f.filename)
            ),
            processing_status="extracted",
            extracted_text=text,
            word_count=len(text.split()),
        )
        db.add(document)
        db.flush()
        for ch in chunks:
            db.add(
                DocumentChunk(
                    institution_id=principal.institution_id,
                    document_id=document.id,
                    ordinal=ch.ordinal,
                    locator=f"{f.filename} · {ch.locator}"[:120]
                    if len(parsed) > 1
                    else ch.locator,
                    text=ch.text,
                    char_start=ch.char_start,
                    char_end=ch.char_end,
                )
            )
    db.flush()

    chunk_rows = version_chunks(db, version)
    profile = engine.build_profile(
        [ChunkIn(str(c.id), c.locator, c.text) for c in chunk_rows]
    )
    profile["hidden_text_chars"] = sum(
        hidden_text_chars(f.filename, f.data) for f, _, _ in parsed
    )
    version.project_profile = profile
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="submission.uploaded",
        target_type="submission",
        target_id=submission.id,
        request_id=request_id,
        details={
            "version": version.version,
            "files": len(parsed),
            "sha256": [hashlib.sha256(f.data).hexdigest()[:16] for f, _, _ in parsed],
        },
    )
    run_evaluation(
        db, submission, assignment, engine, None, principal.user_id, request_id
    )
    return submission


# ---------------------------------------------------------------------------
# evaluation


def interview_turns(db: Session, interview_id: uuid.UUID) -> list[InterviewTurn]:
    return list(
        db.scalars(
            select(InterviewTurn)
            .where(InterviewTurn.interview_id == interview_id)
            .order_by(InterviewTurn.sequence)
        )
    )


def to_turns(rows: list[InterviewTurn]) -> list[TurnIn]:
    return [TurnIn(t.sequence, t.speaker, t.content, dict(t.meta or {})) for t in rows]


def latest_completed_interview(db: Session, submission: Submission) -> Interview | None:
    return db.scalar(
        select(Interview)
        .where(Interview.submission_id == submission.id, Interview.state == "completed")
        .order_by(Interview.started_at.desc())
        .limit(1)
    )


def run_evaluation(
    db: Session,
    submission: Submission,
    assignment: Assignment,
    engine: AIEngine,
    interview: Interview | None,
    actor_id: uuid.UUID | None,
    request_id: str | None,
) -> EvaluationRun:
    rubric = latest_rubric(db, assignment.id, published_only=True)
    assert rubric is not None
    version = current_version(db, submission)
    chunks = [
        ChunkIn(str(c.id), c.locator, c.text) for c in version_chunks(db, version)
    ]
    turns = to_turns(interview_turns(db, interview.id)) if interview else None
    criteria = rubric_criteria(db, rubric.id)
    outcome = engine.evaluate(
        [to_criterion_in(c) for c in criteria],
        chunks,
        version.project_profile,
        turns,
        assignment.viva_required,
    )
    run = EvaluationRun(
        institution_id=submission.institution_id,
        submission_id=submission.id,
        submission_version_id=version.id,
        rubric_version_id=rubric.id,
        interview_id=interview.id if interview else None,
        provider=engine.name,
        model=engine.model,
        status="completed",
        total_recommended=outcome["total"],
        max_total=outcome["max_total"],
        summary=outcome["summary"],
        integrity=_with_extra_flags(
            {**outcome["integrity"], "viva": outcome["viva"]},
            cohort_flags(db, submission, version) + attempt_flags(db, submission),
        ),
    )
    db.add(run)
    db.flush()
    for item in outcome["criteria"]:
        db.add(
            CriterionRecommendation(
                institution_id=submission.institution_id,
                evaluation_run_id=run.id,
                criterion_id=uuid.UUID(item["criterion_id"]),
                recommended_marks=item["recommended_marks"],
                max_marks=item["max_marks"],
                level=item["level"],
                confidence=item["confidence"],
                rationale=item["rationale"],
                evidence=item["evidence"],
            )
        )
    if interview is not None or not assignment.viva_required:
        submission.status = "under_review"
    else:
        submission.status = "viva_pending"
    audit.record(
        db,
        institution_id=submission.institution_id,
        actor_id=actor_id,
        action="evaluation.recommended",
        target_type="submission",
        target_id=submission.id,
        request_id=request_id,
        details={
            "run_id": str(run.id),
            "provider": engine.name,
            "model": engine.model,
            "with_viva": interview is not None,
            "risk": outcome["integrity"]["risk"],
        },
    )
    db.flush()
    return run


def latest_run(db: Session, submission_id: uuid.UUID) -> EvaluationRun | None:
    return db.scalar(
        select(EvaluationRun)
        .where(EvaluationRun.submission_id == submission_id)
        .order_by(EvaluationRun.created_at.desc())
        .limit(1)
    )


def recommendations(db: Session, run_id: uuid.UUID) -> list[CriterionRecommendation]:
    return list(
        db.scalars(
            select(CriterionRecommendation).where(
                CriterionRecommendation.evaluation_run_id == run_id
            )
        )
    )


def latest_decisions(
    db: Session, submission_id: uuid.UUID
) -> dict[uuid.UUID, ScoreDecision]:
    rows = db.scalars(
        select(ScoreDecision)
        .where(ScoreDecision.submission_id == submission_id)
        .order_by(ScoreDecision.created_at)
    )
    return {row.criterion_id: row for row in rows}


GRADE_BANDS = (
    (85, "A+"),
    (75, "A"),
    (65, "B+"),
    (55, "B"),
    (45, "C"),
    (35, "D"),
    (0, "F"),
)


def grade_for(percent: float) -> str:
    for threshold, grade in GRADE_BANDS:
        if percent >= threshold:
            return grade
    return "F"


# ---------------------------------------------------------------------------
# viva


def start_or_resume_interview(
    db: Session,
    principal: Principal,
    submission: Submission,
    assignment: Assignment,
    engine: AIEngine,
    request_id: str | None,
) -> Interview:
    existing = db.scalar(
        select(Interview)
        .where(
            Interview.submission_id == submission.id,
            Interview.state.in_(["in_progress", "completed"]),
        )
        .order_by(Interview.started_at.desc())
        .limit(1)
    )
    if existing is not None:
        return existing
    if submission.status not in {"viva_pending", "under_review"}:
        raise HTTPException(status.HTTP_409_CONFLICT, "Viva not available yet")
    version = current_version(db, submission)
    rubric = latest_rubric(db, assignment.id, published_only=True)
    # The viva follows this assignment's own rubric, custom criteria included.
    plan = engine.plan_viva(
        version.project_profile,
        [to_criterion_in(c) for c in rubric_criteria(db, rubric.id)]
        if rubric is not None
        else None,
        [ChunkIn(str(c.id), c.locator, c.text) for c in version_chunks(db, version)],
    )
    interview = Interview(
        institution_id=principal.institution_id,
        submission_id=submission.id,
        student_id=principal.user_id,
        state="in_progress",
        max_questions=assignment.viva_question_count,
        plan=plan,
        provider=engine.name,
    )
    db.add(interview)
    db.flush()
    question = engine.next_question(
        plan, [], interview.max_questions, version.project_profile
    )
    assert question is not None
    question["check_code"] = new_check_code()
    _append_turn(db, interview, "examiner", question.pop("text"), question)
    submission.status = "viva_in_progress"
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="interview.started",
        target_type="interview",
        target_id=interview.id,
        request_id=request_id,
        details={
            "submission_id": str(submission.id),
            "max_questions": interview.max_questions,
        },
    )
    return interview


def _append_turn(
    db: Session, interview: Interview, speaker: str, content: str, meta: dict[str, Any]
) -> InterviewTurn:
    sequence = (
        db.scalar(
            select(func.max(InterviewTurn.sequence)).where(
                InterviewTurn.interview_id == interview.id
            )
        )
        or 0
    ) + 1
    turn = InterviewTurn(
        institution_id=interview.institution_id,
        interview_id=interview.id,
        sequence=sequence,
        speaker=speaker,
        content=content,
        meta=meta,
    )
    db.add(turn)
    db.flush()
    return turn


class Actor(Protocol):
    """Who an action is recorded against: a signed-in ``Principal``, or the
    student on whose behalf the background worker finishes an answer."""

    @property
    def institution_id(self) -> uuid.UUID: ...

    @property
    def user_id(self) -> uuid.UUID: ...


@dataclass(frozen=True)
class WorkerActor:
    institution_id: uuid.UUID
    user_id: uuid.UUID


def answer_interview(
    db: Session,
    principal: Actor,
    interview: Interview,
    answer: str,
    engine: AIEngine,
    request_id: str | None,
    media: dict[str, Any] | None = None,
) -> Interview:
    if interview.state != "in_progress":
        raise HTTPException(status.HTTP_409_CONFLICT, "Viva is not in progress")
    turns = interview_turns(db, interview.id)
    if not turns or turns[-1].speaker != "examiner":
        raise HTTPException(status.HTTP_409_CONFLICT, "No open question")
    submission = db.get(Submission, interview.submission_id)
    assert submission is not None
    assignment = db.get(Assignment, submission.assignment_id)
    assert assignment is not None
    version = current_version(db, submission)
    document_text = "\n\n".join(c.text for c in version_chunks(db, version))
    question = turns[-1]
    analysis = engine.analyze_answer(
        answer, dict(question.meta), version.project_profile, document_text
    )
    media = media or {"mode": "typed", "fallback_reason": "not given"}
    extra = list(media.get("flags", []))
    if media.get("mode") == "typed" and not typed_by_accommodation(media):
        extra.append("typed_fallback")
    if extra:
        analysis = {**analysis, "flags": [*analysis.get("flags", []), *extra]}
        if "no_speech_detected" in extra:
            analysis["thin"] = True
    _append_turn(
        db,
        interview,
        "student",
        answer,
        {
            "analysis": analysis,
            "topic_id": question.meta.get("topic_id"),
            "answers_sequence": question.sequence,
            "media": media,
        },
    )
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="interview.answer_recorded",
        target_type="interview",
        target_id=interview.id,
        request_id=request_id,
        details={
            "question_sequence": question.sequence,
            "mode": media.get("mode"),
            "stt_engine": (media.get("stt") or {}).get("engine"),
            "sha256": media.get("sha256"),
            "flags": extra,
        },
    )
    all_turns = to_turns(interview_turns(db, interview.id))
    nxt = engine.next_question(
        list(interview.plan),
        all_turns,
        interview.max_questions,
        version.project_profile,
    )
    if nxt is not None:
        nxt["check_code"] = new_check_code()
        _append_turn(db, interview, "examiner", nxt.pop("text"), nxt)
        return interview

    from alita.ai.heuristic import summarise_viva

    interview.state = "completed"
    interview.completed_at = now()
    interview.summary = summarise_viva(all_turns)
    _append_turn(
        db,
        interview,
        "examiner",
        "Thank you — that completes your viva. Your faculty will review the "
        "evaluation and release the official result.",
        {"closing": True},
    )
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="interview.completed",
        target_type="interview",
        target_id=interview.id,
        request_id=request_id,
        details={"answers": interview.summary.get("answers")},
    )
    run_evaluation(
        db, submission, assignment, engine, interview, principal.user_id, request_id
    )
    return interview


def display_name(db: Session, user_id: uuid.UUID) -> str:
    user = db.get(User, user_id)
    return user.display_name if user else "Unknown"


def result_for(db: Session, submission_id: uuid.UUID) -> Result | None:
    return db.scalar(select(Result).where(Result.submission_id == submission_id))


def open_question(db: Session, interview: Interview) -> InterviewTurn | None:
    turns = interview_turns(db, interview.id)
    if interview.state != "in_progress" or not turns:
        return None
    last = turns[-1]
    return last if last.speaker == "examiner" else None


def record_device_check(
    db: Session,
    principal: Principal,
    interview: Interview,
    check: dict[str, Any],
    request_id: str | None,
    agreed_notice: dict[str, Any] | None = None,
) -> None:
    """Store a device check. On the first consent, also store the recording
    notice the student agreed to (:func:`alita.retention.agreed_notice`).
    Later checks never replace it, so a change of retention policy does not
    rewrite what was agreed."""
    media = dict(interview.media or {})
    entry = {**check, "at": now().isoformat()}
    media["device_checks"] = [*media.get("device_checks", []), entry][-10:]
    if check.get("consent") and "consented_at" not in media:
        media["consented_at"] = entry["at"]
        if agreed_notice is not None:
            media["agreed_notice"] = agreed_notice
    interview.media = media
    details: dict[str, Any] = {
        k: check.get(k) for k in ("camera", "microphone", "consent")
    }
    if check.get("consent") and agreed_notice is not None:
        details["notice"] = agreed_notice["id"]
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="interview.device_check",
        target_type="interview",
        target_id=interview.id,
        request_id=request_id,
        details=details,
    )


def bump_no_speech_retry(interview: Interview, question_sequence: int) -> int:
    """Count re-record requests per question; returns the new count."""
    media = dict(interview.media or {})
    retries = dict(media.get("no_speech_retries", {}))
    key = str(question_sequence)
    count = int(retries.get(key, 0)) + 1
    retries[key] = count
    media["no_speech_retries"] = retries
    interview.media = media
    return count


# ---------------------------------------------------------------------------
# cross-submission and attempt signals (faculty-only, never change marks)

SHINGLE = 8
SIMILAR_MEDIUM = 0.3
SIMILAR_HIGH = 0.6
_SEVERITY = {"low": 0, "medium": 1, "high": 2}


def _shingles(text: str) -> set[int]:
    toks = re.findall(r"[a-z0-9]+", text.lower())
    return {
        hash(" ".join(toks[i : i + SHINGLE])) for i in range(len(toks) - SHINGLE + 1)
    }


def _with_extra_flags(
    integrity: dict[str, Any], extra: list[dict[str, str]]
) -> dict[str, Any]:
    if not extra:
        return integrity
    flags = [*integrity.get("flags", []), *extra]
    worst = max((_SEVERITY.get(f["severity"], 0) for f in flags), default=0)
    risk = ["low", "medium", "high"][max(worst, _SEVERITY[integrity["risk"]])]
    return {**integrity, "flags": flags, "risk": risk}


def cohort_flags(
    db: Session, submission: Submission, version: SubmissionVersion
) -> list[dict[str, str]]:
    """Overlap with classmates' current submissions in the same assessment."""
    mine_docs = list(
        db.scalars(select(Document).where(Document.submission_version_id == version.id))
    )
    mine_text = "\n".join(d.extracted_text or "" for d in mine_docs)
    mine = _shingles(mine_text)
    my_hashes = {d.sha256 for d in mine_docs}
    flags: list[dict[str, str]] = []
    others = db.scalars(
        select(Submission).where(
            Submission.assignment_id == submission.assignment_id,
            Submission.institution_id == submission.institution_id,
            Submission.id != submission.id,
        )
    ).all()
    for other in others[:300]:
        ov = db.scalar(
            select(SubmissionVersion).where(
                SubmissionVersion.submission_id == other.id,
                SubmissionVersion.version == other.current_version,
            )
        )
        if ov is None:
            continue
        docs = list(
            db.scalars(select(Document).where(Document.submission_version_id == ov.id))
        )
        name = display_name(db, other.student_id)
        if my_hashes & {d.sha256 for d in docs}:
            flags.append(
                {
                    "code": "identical_file",
                    "severity": "high",
                    "message": f"An uploaded file is byte-for-byte identical to "
                    f"{name}'s submission.",
                }
            )
            continue
        theirs = _shingles("\n".join(d.extracted_text or "" for d in docs))
        if not mine or not theirs:
            continue
        overlap = len(mine & theirs) / min(len(mine), len(theirs))
        if overlap >= SIMILAR_MEDIUM:
            flags.append(
                {
                    "code": "similar_to_classmate",
                    "severity": "high" if overlap >= SIMILAR_HIGH else "medium",
                    "message": f"{round(overlap * 100)}% of 8-word passages also "
                    f"appear in {name}'s submission for this assessment.",
                }
            )
    return flags


def attempt_flags(db: Session, submission: Submission) -> list[dict[str, str]]:
    """Resubmitting resets the viva; record that earlier questions were seen."""
    seen = 0
    for old in db.scalars(
        select(Interview).where(
            Interview.submission_id == submission.id,
            Interview.state == "superseded",
        )
    ):
        if any(t.speaker == "examiner" for t in interview_turns(db, old.id)):
            seen += 1
    if not seen:
        return []
    return [
        {
            "code": "viva_restarted",
            "severity": "medium",
            "message": f"The student resubmitted after seeing questions in {seen} "
            "earlier viva attempt(s); the earlier attempt(s) are kept for review.",
        }
    ]


def lock_interview(db: Session, interview_id: uuid.UUID) -> Interview | None:
    """Row lock (PostgreSQL) so two uploads can't both answer one question."""
    return db.get(Interview, interview_id, with_for_update=True)


def recording_seen_before(db: Session, interview: Interview, sha256: str) -> bool:
    """Exact same bytes already uploaded for any answer in this assessment,
    including answers still waiting for the background worker."""
    submission = db.get(Submission, interview.submission_id)
    if submission is None:
        return False
    from alita import jobs
    from alita.viva_answers import KIND as VIVA_ANSWER_JOB

    for job in jobs.pending(db, interview.institution_id, VIVA_ANSWER_JOB):
        if (job.payload or {}).get("upload_sha256") == sha256:
            return True
    interview_ids = list(
        db.scalars(
            select(Interview.id)
            .join(Submission, Submission.id == Interview.submission_id)
            .where(
                Submission.assignment_id == submission.assignment_id,
                Submission.institution_id == interview.institution_id,
            )
        )
    )
    for turn in db.scalars(
        select(InterviewTurn).where(
            InterviewTurn.interview_id.in_(interview_ids),
            InterviewTurn.speaker == "student",
        )
    ):
        media = (turn.meta or {}).get("media") or {}
        if media.get("upload_sha256") == sha256:
            return True
    return False
