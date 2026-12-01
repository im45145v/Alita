import io
import json
from typing import Any

import docx
import pytest
from pptx import Presentation

from alita.ai import heuristic
from alita.ai.heuristic import ChunkIn, CriterionIn, TurnIn
from alita.ai.provider import HeuristicEngine, OpenAICompatibleEngine, build_engine
from alita.ai.templates import TEMPLATES
from alita.config import load_settings
from alita.demo import samples
from alita.extraction import ExtractionError, build_chunks, extract_segments


def _chunks(text: str) -> list[ChunkIn]:
    _, chunks = build_chunks(extract_segments("r.md", text.encode()))
    return [ChunkIn(f"c{c.ordinal}", c.locator, c.text) for c in chunks]


def _criteria() -> list[CriterionIn]:
    return [
        CriterionIn(
            id=f"k{i}",
            key=c["key"],
            name=c["name"],
            description=c["description"],
            max_marks=c["max_marks"],
            evidence_source=c["evidence_source"],
            signals=c["signals"],
        )
        for i, c in enumerate(TEMPLATES["mba_term_project"]["criteria"])
    ]


def _run_viva(
    profile: dict[str, Any], chunks: list[ChunkIn], answers: list[str]
) -> list[TurnIn]:
    plan = heuristic.plan_viva(profile)
    text = "\n\n".join(c.text for c in chunks)
    turns: list[TurnIn] = []
    it = iter(answers * 3)
    while (q := heuristic.next_question(plan, turns, 6)) is not None:
        turns.append(TurnIn(len(turns) + 1, "examiner", q.pop("text"), q))
        answer = next(it)
        analysis = heuristic.analyze_answer(answer, turns[-1].meta, profile, text)
        turns.append(TurnIn(len(turns) + 1, "student", answer, {"analysis": analysis}))
    return turns


def test_strong_report_scores_well_above_generic_report() -> None:
    strong_chunks = _chunks(samples.STRONG_REPORT)
    weak_chunks = _chunks(samples.GENERIC_REPORT)
    strong = heuristic.evaluate(
        _criteria(), strong_chunks, heuristic.build_profile(strong_chunks), None, True
    )
    weak = heuristic.evaluate(
        _criteria(), weak_chunks, heuristic.build_profile(weak_chunks), None, True
    )
    assert strong["total"] >= 70
    assert weak["total"] <= 40
    assert strong["max_total"] == 100
    flags = {f["code"] for f in weak["integrity"]["flags"]}
    assert "generic_language" in flags


def test_every_document_citation_points_at_a_real_chunk() -> None:
    chunks = _chunks(samples.STRONG_REPORT)
    by_id = {c.id: c for c in chunks}
    result = heuristic.evaluate(
        _criteria(), chunks, heuristic.build_profile(chunks), None, True
    )
    for item in result["criteria"]:
        for ev in item["evidence"]:
            if ev["source"] == "document":
                assert ev["chunk_id"] in by_id
                assert ev["quote"].rstrip("…")[:40] in by_id[ev["chunk_id"]].text


def test_ownership_is_low_confidence_until_viva() -> None:
    chunks = _chunks(samples.STRONG_REPORT)
    result = heuristic.evaluate(
        _criteria(), chunks, heuristic.build_profile(chunks), None, True
    )
    ownership = next(
        c for c in result["criteria"] if c["key"] == "originality_ownership"
    )
    assert ownership["confidence"] == "low"
    assert "viva not yet completed" in ownership["rationale"]


def test_viva_is_grounded_in_the_submission() -> None:
    chunks = _chunks(samples.STRONG_REPORT)
    profile = heuristic.build_profile(chunks)
    plan = heuristic.plan_viva(profile)
    data_q = next(p for p in plan if p["id"] == "data_provenance")
    assert (
        data_q["anchor"] and data_q["anchor"]["quote"].rstrip(". ") in data_q["prompt"]
    )
    assert any(f["name"] == "Porter's Five Forces" for f in profile["frameworks"])


def test_thin_answers_trigger_follow_up_and_high_risk() -> None:
    chunks = _chunks(samples.STRONG_REPORT)
    profile = heuristic.build_profile(chunks)
    turns = _run_viva(profile, chunks, samples.THIN_VIVA_ANSWERS)
    assert any(t.meta.get("follow_up") for t in turns if t.speaker == "examiner")
    result = heuristic.evaluate(_criteria(), chunks, profile, turns, True)
    assert result["integrity"]["risk"] == "high"
    strong_turns = _run_viva(profile, chunks, samples.STRONG_VIVA_ANSWERS)
    strong = heuristic.evaluate(_criteria(), chunks, profile, strong_turns, True)
    own = {r["key"]: r for r in result["criteria"]}["originality_ownership"]
    own_strong = {r["key"]: r for r in strong["criteria"]}["originality_ownership"]
    assert own_strong["recommended_marks"] > own["recommended_marks"]
    assert any(e["source"] == "viva" for e in own_strong["evidence"])


def test_strong_answers_escalate_difficulty() -> None:
    chunks = _chunks(samples.STRONG_REPORT)
    profile = heuristic.build_profile(chunks)
    turns = _run_viva(profile, chunks, samples.STRONG_VIVA_ANSWERS)
    assert any(
        t.meta.get("difficulty") == "challenge"
        for t in turns
        if t.speaker == "examiner"
    )
    examiner = [t for t in turns if t.speaker == "examiner"]
    assert examiner[-1].meta["topic_id"] == "reflection_contribution"


def test_answer_copied_from_report_is_flagged() -> None:
    chunks = _chunks(samples.STRONG_REPORT)
    profile = heuristic.build_profile(chunks)
    copied = chunks[3].text
    analysis = heuristic.analyze_answer(
        copied, {}, profile, "\n\n".join(c.text for c in chunks)
    )
    assert "read_from_report" in analysis["flags"]


def test_docx_and_pptx_extraction_keeps_provenance() -> None:
    document = docx.Document()
    document.add_heading("Executive Summary", level=1)
    document.add_paragraph("We recommend entering Pune. Revenue grows 12%.")
    buf = io.BytesIO()
    document.save(buf)
    segments = extract_segments("report.docx", buf.getvalue())
    assert segments[0].locator == "§ Executive Summary"
    assert "Pune" in segments[0].text

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "Market sizing"
    slide.placeholders[1].text_frame.text = "TAM is ₹4,000 crore"
    buf = io.BytesIO()
    deck.save(buf)
    segments = extract_segments("deck.pptx", buf.getvalue())
    assert segments[0].locator == "Slide 1"
    assert "₹4,000 crore" in segments[0].text


def test_extraction_rejects_unknown_types() -> None:
    with pytest.raises(ExtractionError):
        extract_segments("x.exe", b"MZ")
    with pytest.raises(ExtractionError):
        extract_segments("x.docx", b"not a zip")


def test_remote_llm_endpoints_are_refused_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_PROVIDER", "openai_compatible")
    monkeypatch.setenv("AI_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("AI_MODEL", "some-model")
    monkeypatch.setenv("AI_API_KEY", "sk-test")
    assert isinstance(build_engine(load_settings()), HeuristicEngine)
    assert not isinstance(build_engine(load_settings()), OpenAICompatibleEngine)
    monkeypatch.setenv("AI_BASE_URL", "http://localhost:11434/v1")
    assert isinstance(build_engine(load_settings()), OpenAICompatibleEngine)


def test_llm_refinement_drops_invented_citations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = OpenAICompatibleEngine("http://localhost:11434/v1", "local", None)
    chunks = _chunks(samples.STRONG_REPORT)

    def fake_chat(system: str, user: str) -> str:
        return json.dumps(
            {"adjust": 0.9, "rationale": "Solid.", "chunk_ids": ["c1", "made-up-id"]}
        )

    monkeypatch.setattr(engine, "_chat", fake_chat)
    base = heuristic.evaluate(
        _criteria(), chunks, heuristic.build_profile(chunks), None, True
    )
    refined = engine.evaluate(
        _criteria(), chunks, heuristic.build_profile(chunks), None, True
    )
    for before, after in zip(base["criteria"], refined["criteria"], strict=True):
        assert after["score"] - before["score"] <= 0.15 + 1e-9  # bounded adjustment
        ids = {e.get("chunk_id") for e in after["evidence"]}
        assert "made-up-id" not in ids


def test_llm_failure_falls_back_to_heuristic(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = OpenAICompatibleEngine("http://localhost:11434/v1", "local", None)

    def boom(system: str, user: str) -> str:
        raise OSError("offline")

    monkeypatch.setattr(engine, "_chat", boom)
    chunks = _chunks(samples.STRONG_REPORT)
    profile = heuristic.build_profile(chunks)
    q = engine.next_question(heuristic.plan_viva(profile), [], 6, profile)
    assert q is not None and q["text"]
    result = engine.evaluate(_criteria(), chunks, profile, None, True)
    assert result["total"] > 0
