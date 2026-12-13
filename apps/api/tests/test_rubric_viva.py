"""The viva follows the assignment's own rubric, not a fixed MBA script."""

from typing import Any

from alita.ai import heuristic
from alita.ai.heuristic import ChunkIn, CriterionIn, TurnIn
from alita.ai.templates import CREATIVITY_CRITERION, TEMPLATES
from alita.demo import samples
from alita.extraction import build_chunks, extract_segments


def _chunks(text: str) -> list[ChunkIn]:
    _, chunks = build_chunks(extract_segments("r.md", text.encode()))
    return [ChunkIn(f"c{c.ordinal}", c.locator, c.text) for c in chunks]


def _crit(
    key: str,
    name: str,
    marks: float,
    description: str = "",
    source: str = "document",
    signals: list[str] | None = None,
) -> CriterionIn:
    return CriterionIn(
        id=key,
        key=key,
        name=name,
        description=description,
        max_marks=marks,
        evidence_source=source,
        signals=signals or [],
    )


def _template_criteria() -> list[CriterionIn]:
    return [
        _crit(
            c["key"],
            c["name"],
            c["max_marks"],
            c["description"],
            c["evidence_source"],
            c["signals"],
        )
        for c in TEMPLATES["mba_term_project"]["criteria"]
    ]


def _asked(plan: list[dict[str, Any]], max_questions: int) -> list[dict[str, Any]]:
    """Questions a student who always answers well would be asked."""
    turns: list[TurnIn] = []
    while (q := heuristic.next_question(plan, turns, max_questions)) is not None:
        turns.append(TurnIn(len(turns) + 1, "examiner", q.pop("text"), q))
        turns.append(TurnIn(len(turns) + 1, "student", "answer", {"analysis": {}}))
    return [t.meta for t in turns if t.speaker == "examiner"]


REPORT = """# Campus food app

We interviewed 42 students about late-night food options in the hostel blocks.
Our user research showed that students value delivery speed over menu variety.
We recommend a pilot with two canteens in the first quarter.
Instead of a delivery fleet we chose a pickup locker, unlike the existing apps.
"""


def test_custom_criterion_gets_a_question_anchored_in_the_submission() -> None:
    chunks = _chunks(REPORT)
    profile = heuristic.build_profile(chunks)
    criteria = [
        _crit("user_research", "User research", 30, "Quality of user research"),
        _crit("recommendation_implementation", "Recommendation", 20),
    ]
    plan = heuristic.plan_viva(profile, criteria, chunks)
    topic = next(p for p in plan if p["criterion_key"] == "user_research")
    assert topic["anchor"] is not None
    assert "user research" in topic["anchor"]["quote"].lower()
    assert topic["anchor"]["quote"].rstrip(". ") in topic["prompt"]
    assert "User research" in topic["prompt"]
    assert topic["challenge"]


def test_custom_criterion_without_a_match_asks_where_the_work_shows_it() -> None:
    chunks = _chunks(REPORT)
    profile = heuristic.build_profile(chunks)
    criteria = [_crit("ethics", "Ethical considerations", 10, "Consent, privacy")]
    plan = heuristic.plan_viva(profile, criteria, chunks)
    topic = next(p for p in plan if p["criterion_key"] == "ethics")
    assert topic["anchor"] is None
    assert "Point me to the part of your submission" in topic["prompt"]


def test_rubric_without_default_keys_drops_their_questions() -> None:
    chunks = _chunks(samples.STRONG_REPORT)
    profile = heuristic.build_profile(chunks)
    criteria = [_crit("design", "Design quality", 50), _crit("ux", "Usability", 50)]
    plan = heuristic.plan_viva(profile, criteria, chunks)
    keys = {p["criterion_key"] for p in plan}
    assert keys == {"design", "ux", None}
    # The ownership questions stay as integrity checks, tagged to no criterion.
    assert plan[0]["id"] == "context_ownership"
    assert plan[0]["integrity_check"] is True
    assert plan[-1]["id"] == "reflection_contribution"
    assert not any(p["id"] == "framework_judgement" for p in plan)


def test_ownership_questions_feed_a_viva_criterion_with_another_key() -> None:
    chunks = _chunks(samples.STRONG_REPORT)
    profile = heuristic.build_profile(chunks)
    criteria = [
        _crit("analysis_evidence", "Analysis", 60),
        _crit("defence", "Defence of the work", 40, source="viva"),
    ]
    plan = heuristic.plan_viva(profile, criteria, chunks)
    assert plan[0]["criterion_key"] == "defence"
    assert not any(p["id"] == "rubric:defence" for p in plan)


def test_highest_mark_criteria_are_asked_first_within_the_question_limit() -> None:
    chunks = _chunks(samples.STRONG_REPORT)
    profile = heuristic.build_profile(chunks)
    criteria = [*_template_criteria(), _crit("user_research", "User research", 40)]
    plan = heuristic.plan_viva(profile, criteria, chunks)
    asked = _asked(plan, 5)
    keys = [q["criterion_key"] for q in asked]
    assert asked[0]["topic_id"] == "context_ownership"
    assert asked[-1]["topic_id"] == "reflection_contribution"
    # 40 marks, then 25 (analysis), then 20 (recommendation).
    assert keys[1:4] == [
        "user_research",
        "analysis_evidence",
        "recommendation_implementation",
    ]
    # Every rubric criterion is planned once before any second question.
    firsts = [p["criterion_key"] for p in plan[1:-1]][: len(criteria) - 1]
    assert len(set(firsts)) == len(firsts)


def test_default_plan_is_unchanged_without_a_rubric() -> None:
    chunks = _chunks(samples.STRONG_REPORT)
    profile = heuristic.build_profile(chunks)
    ids = [p["id"] for p in heuristic.plan_viva(profile)]
    assert ids[0] == "context_ownership"
    assert "rubric:problem_definition" not in ids


def test_creativity_criterion_probes_alternatives_and_own_ideas() -> None:
    chunks = _chunks(REPORT)
    profile = heuristic.build_profile(chunks)
    creative = _crit(
        CREATIVITY_CRITERION["key"],
        CREATIVITY_CRITERION["name"],
        10,
        CREATIVITY_CRITERION["description"],
    )
    plan = heuristic.plan_viva(profile, [creative], chunks)
    topic = next(p for p in plan if p["criterion_key"] == creative.key)
    assert "alternatives" in topic["prompt"]
    assert "your own" in topic["prompt"]
    assert topic["anchor"] is not None
    assert "instead of" in topic["anchor"]["quote"].lower()
    signals = heuristic._signals_for(creative)
    assert {"alternative", "instead of", "trade-off", "we tested"} <= set(signals)


def test_ownership_criterion_is_not_mistaken_for_creativity() -> None:
    ownership = next(
        c for c in _template_criteria() if c.key == "originality_ownership"
    )
    assert not heuristic.is_creativity_criterion(ownership)
    assert heuristic.is_creativity_criterion(
        _crit("ideas", "Innovation", 10, "Novel ideas")
    )


def test_thin_answer_on_a_rubric_question_gets_a_probe() -> None:
    chunks = _chunks(REPORT)
    profile = heuristic.build_profile(chunks)
    criteria = [_crit("user_research", "User research", 30)]
    plan = heuristic.plan_viva(profile, criteria, chunks)
    rubric_topic = next(p for p in plan if p["id"] == "rubric:user_research")
    turns = [
        TurnIn(1, "examiner", rubric_topic["prompt"], {"topic_id": rubric_topic["id"]}),
        TurnIn(2, "student", "not sure", {"analysis": {"thin": True}}),
    ]
    q = heuristic.next_question(plan, turns, 6)
    assert q is not None and q["follow_up"] is True
    assert q["criterion_key"] == "user_research"
    assert "User research" in q["text"]


def test_templates_keep_their_totals() -> None:
    for template in TEMPLATES.values():
        assert sum(c["max_marks"] for c in template["criteria"]) == 100
        assert all(
            c["key"] != CREATIVITY_CRITERION["key"] for c in template["criteria"]
        )


def test_viva_asks_about_the_assignments_custom_criterion(login) -> None:  # type: ignore[no-untyped-def]
    faculty = login("ananya.rao@dim.edu")
    student = login("aarav@dim.edu")
    course = next(
        c for c in faculty.get("/api/v1/courses").json() if c["code"] == "SM-401"
    )
    created = faculty.post(
        "/api/v1/assignments",
        json={
            "course_id": course["id"],
            "title": "Pricing study with user research",
            "kind": "term_project",
            "brief": "Recommend a pricing strategy.",
            "template_code": "mba_term_project",
            "viva_question_count": 5,
        },
    ).json()
    rubric = faculty.put(
        f"/api/v1/assignments/{created['id']}/rubric",
        json={
            "criteria": [
                {"key": "analysis_evidence", "name": "Analysis", "max_marks": 60},
                {
                    "key": "user_research",
                    "name": "User research",
                    "description": "Talks to real customers and learns from them.",
                    "max_marks": 40,
                },
            ]
        },
    )
    assert rubric.status_code == 200, rubric.text
    published = faculty.post(f"/api/v1/assignments/{created['id']}/publish")
    assert published.status_code == 200, published.text
    sub = student.post(
        f"/api/v1/assignments/{created['id']}/submissions",
        files={"files": ("report.md", samples.STRONG_REPORT.encode(), "text/markdown")},
    ).json()
    interview = student.post(f"/api/v1/submissions/{sub['id']}/interview").json()
    answers = iter(samples.STRONG_VIVA_ANSWERS * 3)
    while interview["state"] == "in_progress":
        interview = student.post(
            f"/api/v1/interviews/{interview['id']}/answers",
            json={"content": next(answers)},
        ).json()
    questions = [t["content"] for t in interview["turns"] if t["speaker"] == "examiner"]
    assert any("User research" in q for q in questions)
    # Structuring is not in this rubric, so its question is not asked.
    assert not any(
        q.startswith(("You used", "How did you structure")) for q in questions
    )


def test_catalog_offers_creativity_as_optional_criterion(login: Any) -> None:
    faculty = login("ananya.rao@dim.edu")
    body = faculty.get("/api/v1/catalog").json()
    assert set(body) == {"kinds", "templates", "optional_criteria"}
    template_fields = set(body["templates"][0]["criteria"][0])
    [optional] = body["optional_criteria"]
    assert set(optional) == template_fields
    assert optional["key"] == CREATIVITY_CRITERION["key"]
    assert optional["name"] == "Creativity & original thinking"
    assert optional["max_marks"] > 0
    assert optional["descriptors"] == CREATIVITY_CRITERION["descriptors"]
    # Not added to any template: their totals are unchanged.
    for t in body["templates"]:
        assert optional["key"] not in {c["key"] for c in t["criteria"]}
