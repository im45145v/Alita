"""MBA rubric templates, written in IIM / PGP assessment language.

Descriptors are four performance bands. ``signals`` feed the offline
evidence retriever; custom criteria fall back to their own name/description.
"""

from typing import Any

BANDS = ("Exemplary", "Proficient", "Developing", "Beginning")

_PROBLEM = {
    "key": "problem_definition",
    "name": "Problem definition & business context",
    "description": (
        "Frames a sharp, decision-oriented business problem with context, "
        "stakeholders, scope and measurable objectives."
    ),
    "evidence_source": "document",
    "descriptors": {
        "Exemplary": "Crisp decision question, quantified objective, clear scope "
        "and stakeholders; context explains why now.",
        "Proficient": "Clear problem and objectives; scope or stakeholders "
        "partly implicit.",
        "Developing": "Topic described rather than a problem; objectives vague.",
        "Beginning": "No identifiable problem statement or objectives.",
    },
    "signals": [
        "problem",
        "problem statement",
        "objective",
        "objectives",
        "research question",
        "scope",
        "hypothesis",
        "stakeholder",
        "challenge",
        "decision",
        "key question",
        "context",
        "pain point",
        "goal",
        "aim",
    ],
}

_FRAMEWORK = {
    "key": "structuring_frameworks",
    "name": "Structuring & frameworks",
    "description": (
        "Structures the problem logically (MECE / issue tree) and applies "
        "management frameworks with judgement rather than as templates."
    ),
    "evidence_source": "document",
    "descriptors": {
        "Exemplary": "Frameworks are chosen for the problem, applied to the "
        "data, and their limits acknowledged.",
        "Proficient": "Appropriate frameworks applied with some linkage to "
        "the conclusion.",
        "Developing": "Frameworks listed or filled mechanically.",
        "Beginning": "No discernible structure or framework.",
    },
    "signals": [
        "framework",
        "swot",
        "porter",
        "five forces",
        "pestel",
        "pestle",
        "bcg",
        "ansoff",
        "value chain",
        "stp",
        "segmentation",
        "targeting",
        "positioning",
        "4p",
        "marketing mix",
        "mece",
        "issue tree",
        "balanced scorecard",
        "blue ocean",
        "jobs to be done",
        "vrio",
        "mckinsey 7s",
        "7s",
        "business model canvas",
        "tam",
        "porter's",
        "structure",
        "approach",
        "methodology",
    ],
}

_ANALYSIS = {
    "key": "analysis_evidence",
    "name": "Analysis & use of data",
    "description": (
        "Uses primary/secondary data and quantitative techniques rigorously; "
        "numbers are sourced, interpreted and stress-tested."
    ),
    "evidence_source": "document",
    "descriptors": {
        "Exemplary": "Sourced data, sound method (e.g. NPV, regression, "
        "survey with n), sensitivity analysis, insight beyond description.",
        "Proficient": "Relevant data and methods; limited sensitivity or "
        "sourcing gaps.",
        "Developing": "Mostly descriptive; few numbers or unsourced figures.",
        "Beginning": "Assertions without data.",
    },
    "signals": [
        "data",
        "survey",
        "respondents",
        "sample",
        "interview",
        "interviews",
        "regression",
        "npv",
        "irr",
        "cagr",
        "sensitivity",
        "break-even",
        "breakeven",
        "margin",
        "revenue",
        "cost",
        "market size",
        "share",
        "analysis",
        "primary research",
        "secondary research",
        "source",
        "annual report",
        "conjoint",
        "correlation",
        "forecast",
        "crore",
        "lakh",
        "inr",
        "₹",
        "%",
        "n =",
        "n=",
        "payback",
        "roi",
        "unit economics",
    ],
}

_RECOMMEND = {
    "key": "recommendation_implementation",
    "name": "Recommendation & implementation plan",
    "description": (
        "Makes a clear, defensible recommendation with trade-offs, a phased "
        "roadmap, owners, KPIs, budget and risks."
    ),
    "evidence_source": "document",
    "descriptors": {
        "Exemplary": "Actionable recommendation tied to analysis; roadmap, "
        "KPIs, risks and mitigations are specific.",
        "Proficient": "Clear recommendation; implementation partly specified.",
        "Developing": "Generic suggestions; little on execution.",
        "Beginning": "No recommendation.",
    },
    "signals": [
        "recommend",
        "recommendation",
        "we propose",
        "should",
        "roadmap",
        "phase",
        "timeline",
        "kpi",
        "kpis",
        "milestone",
        "budget",
        "risk",
        "mitigation",
        "pilot",
        "rollout",
        "implementation",
        "owner",
        "quarter",
        "month",
        "action plan",
        "trade-off",
        "next steps",
    ],
}

_COMMUNICATION = {
    "key": "communication",
    "name": "Communication & storyline",
    "description": (
        "Executive summary first, pyramid-style storyline, clean exhibits and "
        "concise business writing."
    ),
    "evidence_source": "document",
    "descriptors": {
        "Exemplary": "Answer-first executive summary, logical flow, exhibits "
        "carry the argument.",
        "Proficient": "Well organised; summary or exhibits could be sharper.",
        "Developing": "Hard to follow; key message buried.",
        "Beginning": "Disorganised.",
    },
    "signals": [
        "executive summary",
        "summary",
        "conclusion",
        "exhibit",
        "figure",
        "table",
        "in summary",
        "key takeaway",
        "appendix",
        "storyline",
    ],
}

_OWNERSHIP = {
    "key": "originality_ownership",
    "name": "Originality & ownership (viva-verified)",
    "description": (
        "The student demonstrably did the work: explains choices, data "
        "provenance and trade-offs in the viva with specifics consistent "
        "with the report."
    ),
    "evidence_source": "viva",
    "descriptors": {
        "Exemplary": "Specific, consistent, first-hand answers; defends and "
        "critiques own work under probing.",
        "Proficient": "Mostly specific answers with minor gaps.",
        "Developing": "Generic answers; struggles to explain own numbers.",
        "Beginning": "Cannot explain the work; answers contradict report.",
    },
    "signals": [
        "we interviewed",
        "i interviewed",
        "our survey",
        "field visit",
        "primary research",
        "i calculated",
        "we calculated",
        "our team",
        "internship",
        "my mentor",
        "we spoke",
        "i spoke",
        "we collected",
    ],
}


# Optional criterion faculty can add to any rubric with their own marks. It
# is not part of any template, so template weights and totals are unchanged.
# The viva asks which alternatives the student rejected and which idea was
# their own; the report retriever looks for options weighed and tested.
CREATIVITY_CRITERION: dict[str, Any] = {
    "key": "creativity_original_thinking",
    "name": "Creativity & original thinking",
    "description": (
        "Proposes ideas of the student's own, considers and rejects "
        "alternatives for stated reasons, and goes beyond the standard answer."
    ),
    "evidence_source": "document",
    "descriptors": {
        "Exemplary": "An idea of their own, alternatives weighed and tested, "
        "and a clear reason for the choice; defends it under probing.",
        "Proficient": "Some original thinking with alternatives mentioned; "
        "reasons partly stated.",
        "Developing": "Mostly the standard answer; alternatives not explored.",
        "Beginning": "No original idea or alternatives considered.",
    },
    "signals": [],
}


def _crit(base: dict[str, Any], marks: float, **overrides: Any) -> dict[str, Any]:
    return {**base, "max_marks": marks, **overrides}


TEMPLATES: dict[str, dict[str, Any]] = {
    "mba_term_project": {
        "code": "mba_term_project",
        "name": "MBA term / capstone project",
        "description": "Default for PGP term projects and capstones (100 marks).",
        "kinds": ["term_project", "capstone"],
        "criteria": [
            _crit(_PROBLEM, 15),
            _crit(_FRAMEWORK, 15),
            _crit(_ANALYSIS, 25),
            _crit(_RECOMMEND, 20),
            _crit(_COMMUNICATION, 10),
            _crit(_OWNERSHIP, 15),
        ],
    },
    "mba_sip": {
        "code": "mba_sip",
        "name": "Summer internship project (SIP)",
        "description": "Internship report + viva; weights organisational impact.",
        "kinds": ["internship"],
        "criteria": [
            _crit(
                _PROBLEM,
                15,
                name="Problem definition & organisational context",
            ),
            _crit(_ANALYSIS, 25),
            _crit(
                _RECOMMEND,
                25,
                name="Recommendations & business impact",
            ),
            _crit(_FRAMEWORK, 10),
            _crit(_COMMUNICATION, 5),
            _crit(_OWNERSHIP, 20),
        ],
    },
    "mba_live_case": {
        "code": "mba_live_case",
        "name": "Live case / case competition",
        "description": "Short-format case deck judged on insight and defence.",
        "kinds": ["case_competition"],
        "criteria": [
            _crit(_PROBLEM, 10),
            _crit(_FRAMEWORK, 20),
            _crit(_ANALYSIS, 20),
            _crit(_RECOMMEND, 25),
            _crit(_COMMUNICATION, 15),
            _crit(_OWNERSHIP, 10, name="Q&A defence & ownership (viva)"),
        ],
    },
    "mba_dissertation": {
        "code": "mba_dissertation",
        "name": "Dissertation / research project",
        "description": "Research-heavy; method and data weighted highest.",
        "kinds": ["dissertation"],
        "criteria": [
            _crit(_PROBLEM, 15, name="Research question & literature context"),
            _crit(_FRAMEWORK, 15, name="Conceptual framework & methodology"),
            _crit(_ANALYSIS, 30),
            _crit(_RECOMMEND, 15, name="Findings, implications & limitations"),
            _crit(_COMMUNICATION, 10),
            _crit(_OWNERSHIP, 15),
        ],
    },
}

ASSIGNMENT_KINDS = {
    "term_project": "Term project",
    "capstone": "Capstone",
    "internship": "Summer internship (SIP)",
    "case_competition": "Live case / competition",
    "dissertation": "Dissertation",
    "other": "Other",
}
