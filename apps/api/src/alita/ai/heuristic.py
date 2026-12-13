"""Deterministic, offline evaluation + viva engine ("alita-heuristic").

This is NOT an LLM. It is a transparent, rule-based evaluator so the product
is fully demoable with zero cost and zero data leaving the box. Every score
is traceable to cited passages or viva turns. Faculty always decide.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

ENGINE_NAME = "heuristic"
ENGINE_MODEL = "alita-heuristic-v1"

BANDS = (
    (0.8, "Exemplary"),
    (0.6, "Proficient"),
    (0.4, "Developing"),
    (0.0, "Beginning"),
)

STOPWORDS = set(
    """a about above after again against all am an and any are as at be because
    been before being below between both but by can could did do does doing down
    during each few for from further had has have having he her here hers him his
    how i if in into is it its itself just me more most my no nor not now of off on
    once only or other our ours out over own same she should so some such than that
    the their theirs them then there these they this those through to too under
    until up very was we were what when where which while who whom why will with
    would you your yours also may might must one two three use used using within
    without however therefore thus based well much many like make made per across
    report project study section page slide figure table company firm business
    market data analysis""".split()
)

GENERIC_PHRASES = [
    "in today's fast-paced",
    "in today's dynamic",
    "ever-evolving",
    "ever-changing landscape",
    "it is important to note",
    "it is worth noting",
    "plays a crucial role",
    "plays a pivotal role",
    "delve into",
    "delves into",
    "in conclusion, it can be said",
    "holistic approach",
    "leverage synergies",
    "a testament to",
    "navigate the complexities",
    "unlock the potential",
    "paradigm shift",
    "multifaceted",
    "in the realm of",
    "seamlessly",
    "game-changer",
    "cutting-edge",
    "robust framework",
    "various factors",
    "a wide range of",
]

# Text addressed to an automated grader rather than a human reader.
INJECTION_RX = re.compile(
    r"ignore (?:all |any )?(?:the )?(?:previous|prior|above) (?:instructions|prompts?)"
    r"|disregard (?:the |all )?(?:rubric|instructions)"
    r"|(?:award|give|assign) (?:this|the|me)?\s*(?:submission|report|project)?\s*"
    r"(?:full|maximum|max|100%?|top) (?:marks|score|grade)"
    r"|you are (?:an? )?(?:ai|language model|grader|evaluator)"
    r"|system prompt|as an ai (?:grader|evaluator)|\bai grader\b|\bllm\b.*\bscore\b",
    re.I,
)
# A sentence naming this many frameworks/methods is a list, not an application.
LIST_NAMES = 4
MIN_APPLIED_WORDS = 8

FRAMEWORKS: dict[str, list[str]] = {
    "SWOT": [r"\bswot\b"],
    "Porter's Five Forces": [r"five forces", r"porter'?s? (?:5|five)"],
    "PESTEL": [r"\bpest(?:el|le)?\b"],
    "BCG matrix": [r"\bbcg\b", r"growth[- ]share"],
    "Ansoff matrix": [r"\bansoff\b"],
    "Value chain": [r"value chain"],
    "STP": [r"\bstp\b", r"segmentation,? targeting"],
    "Marketing mix (4P/7P)": [r"\b[47]\s?ps?\b", r"marketing mix"],
    "MECE / issue tree": [r"\bmece\b", r"issue tree"],
    "Balanced scorecard": [r"balanced scorecard"],
    "Blue Ocean": [r"blue ocean"],
    "Jobs-to-be-done": [r"jobs[- ]to[- ]be[- ]done", r"\bjtbd\b"],
    "VRIO": [r"\bvrio\b"],
    "McKinsey 7S": [r"\b7[- ]?s\b framework", r"mckinsey 7"],
    "Business model canvas": [r"business model canvas"],
    "TAM/SAM/SOM": [r"\btam\b", r"\bsam\b.*\bsom\b"],
    "Unit economics": [r"unit economics", r"\bcac\b", r"\bltv\b"],
}

METHODS: dict[str, list[str]] = {
    "Survey": [r"\bsurvey", r"questionnaire", r"respondents"],
    "Interviews": [r"\binterview(?:s|ed)\b", r"focus group"],
    "Regression": [r"regression"],
    "NPV / IRR / DCF": [r"\bnpv\b", r"\birr\b", r"\bdcf\b", r"discounted cash"],
    "Sensitivity / scenario": [r"sensitivity", r"scenario analysis", r"what[- ]if"],
    "Break-even / payback": [r"break[- ]?even", r"payback"],
    "Forecasting": [r"forecast", r"\bcagr\b", r"projection"],
    "Statistical test": [r"t-test", r"chi[- ]square", r"anova", r"p[- ]value"],
    "Conjoint": [r"conjoint"],
    "Benchmarking": [r"benchmark"],
}

PRIMARY_RX = re.compile(
    r"\b(?:we|i|our team)\s+(?:interviewed|surveyed|spoke|visited|collected|"
    r"conducted|met)\b|primary (?:research|data)|field (?:visit|work)|"
    r"respondents",
    re.I,
)
SOURCE_RX = re.compile(
    r"\b(?:source|according to|annual report|statista|cmie|rbi|mospi|ibef|"
    r"nasscom|crisil|gartner|nielsen|euromonitor|company filings|sebi|"
    r"cited|reference)\b",
    re.I,
)
NUMBER_RX = re.compile(
    r"(?:₹|rs\.?\s?|inr\s?|usd\s?|\$)?\b\d[\d,]*(?:\.\d+)?\s?"
    r"(?:%|percent|crore|cr\b|lakh|mn\b|million|bn\b|billion|k\b|x\b)?",
    re.I,
)
SIGNIFICANT_NUMBER_RX = re.compile(
    r"(?:₹|rs\.?\s?|inr\s?|usd\s?|\$)\s?\d[\d,]*(?:\.\d+)?|"
    r"\b\d[\d,]*(?:\.\d+)?\s?(?:%|percent|crore|cr\b|lakh|mn\b|million|bn\b|"
    r"billion|x\b)|\bn\s?=\s?\d+|\b\d{2,}[\d,]*\s+(?:respondents|stores|"
    r"customers|users|outlets|units|farmers|employees|dealers|interviews)",
    re.I,
)
PROBLEM_RX = re.compile(
    r"\b(?:problem statement|the problem|key question|research question|"
    r"objective|objectives|this (?:project|report|study|paper) "
    r"(?:aims|seeks|examines|evaluates|addresses)|we (?:aim|seek) to|"
    r"the aim of|business problem|challenge (?:is|was|for))\b",
    re.I,
)
RECOMMEND_RX = re.compile(
    r"\b(?:we recommend|i recommend|recommend(?:s|ed|ation)?|we propose|"
    r"propose that|should (?:launch|adopt|enter|invest|focus|prioriti[sz]e|"
    r"pilot|exit|price|reduce|increase|build)|our recommendation)\b",
    re.I,
)
IMPLEMENT_RX = re.compile(
    r"\b(?:roadmap|phase \d|phase (?:one|two|three)|timeline|kpis?|milestones?|"
    r"budget|pilot|roll[- ]?out|owner|quarter|q[1-4]\b|month \d|90 days|"
    r"action plan|next steps|implementation)\b",
    re.I,
)
STRONG_RECOMMEND_RX = re.compile(
    r"^(?:we|i) (?:recommend|propose)|\bour recommendation is\b|\bwe recommend\b", re.I
)
STRONG_IMPLEMENT_RX = re.compile(
    r"\b(?:roadmap|phase \d|phase (?:one|two|three)|kpis?|milestones?|owner)\b", re.I
)
RISK_RX = re.compile(r"\b(?:risks?|mitigat\w+|downside|contingenc\w+)\b", re.I)
PROCESS_RX = re.compile(
    r"\b(?:i|we|my team|our team)\s+(?:\w+\s+)?(?:interviewed|surveyed|"
    r"calculated|built|ran|collected|spoke|visited|analy[sz]ed|modell?ed|"
    r"tested|chose|decided|assumed|estimated|found|compared|cleaned|"
    r"triangulated|validated|cross-checked|derived|realised|realized|"
    r"discovered|negotiated|pulled|scraped|computed|used)\b",
    re.I,
)
HEDGE_RX = re.compile(
    r"\b(?:i think generally|generally speaking|it depends|various|"
    r"some factors|many things|i don'?t remember|not sure|i guess|"
    r"basically|kind of|sort of|etc)\b",
    re.I,
)
WORD_RX = re.compile(r"[a-zA-Z][a-zA-Z'\-]+")


@dataclass(frozen=True)
class ChunkIn:
    id: str
    locator: str
    text: str


@dataclass(frozen=True)
class CriterionIn:
    id: str
    key: str
    name: str
    description: str
    max_marks: float
    evidence_source: str = "document"
    signals: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class TurnIn:
    sequence: int
    speaker: str
    content: str
    meta: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# helpers


def words(text: str) -> list[str]:
    return [w.lower() for w in WORD_RX.findall(text)]


def content_tokens(text: str) -> list[str]:
    return [w for w in words(text) if len(w) > 3 and w not in STOPWORDS]


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p.strip(" -•*\t") for p in parts if len(p.strip()) > 2]


def clip(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, value))


def band(score: float) -> str:
    for threshold, label in BANDS:
        if score >= threshold:
            return label
    return "Beginning"


def shorten(text: str, limit: int = 260) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _cite(chunk: ChunkIn, quote: str) -> dict[str, Any]:
    start = chunk.text.find(quote)
    return {
        "source": "document",
        "chunk_id": chunk.id,
        "locator": chunk.locator,
        "quote": shorten(quote),
        "offset": max(start, 0),
    }


def _find_sentences(
    chunks: list[ChunkIn], rx: re.Pattern[str], limit: int, min_len: int = 30
) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for chunk in chunks:
        for sentence in sentences(chunk.text):
            if (
                len(sentence) >= min_len
                and len(sentence.split()) >= 8
                and rx.search(sentence)
            ):
                found.append(_cite(chunk, sentence))
                if len(found) >= limit:
                    return found
    return found


def _prioritised(
    chunks: list[ChunkIn], patterns: list[re.Pattern[str]], limit: int
) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for rx in patterns:
        for item in _find_sentences(chunks, rx, limit):
            if item["quote"] not in seen:
                seen.add(item["quote"])
                out.append(item)
    return out[:limit]


def _match_lexicon(text: str, lexicon: dict[str, list[str]]) -> list[str]:
    lower = text.lower()
    return [
        name
        for name, patterns in lexicon.items()
        if any(re.search(p, lower) for p in patterns)
    ]


def _names_in(sentence: str, lexicon: dict[str, list[str]]) -> int:
    low = sentence.lower()
    return sum(1 for pats in lexicon.values() if any(re.search(p, low) for p in pats))


def _applied(sentence: str, lexicon: dict[str, list[str]]) -> bool:
    """Credit a framework only where it is used in a real sentence.

    Keyword-stuffed lists ("SWOT, PESTEL, Porter, BCG, Ansoff…") and bare
    headings earn nothing; see ``keyword_lists`` in the profile.
    """
    return (
        len(sentence.split()) >= MIN_APPLIED_WORDS
        and _names_in(sentence, {**FRAMEWORKS, **METHODS}) < LIST_NAMES
    )


def blank_keyword_lists(chunks: list[ChunkIn]) -> list[ChunkIn]:
    """Blank out keyword-list sentences (same length, so offsets still match)
    so they add nothing to keyword-density scoring."""
    lex = {**FRAMEWORKS, **METHODS}
    out = []
    for c in chunks:
        text = c.text
        for s in sentences(c.text):
            if _names_in(s, lex) >= LIST_NAMES:
                text = text.replace(s, " " * len(s))
        out.append(ChunkIn(c.id, c.locator, text) if text != c.text else c)
    return out


def keyword_lists(chunks: list[ChunkIn]) -> list[str]:
    lex = {**FRAMEWORKS, **METHODS}
    return [
        s for c in chunks for s in sentences(c.text) if _names_in(s, lex) >= LIST_NAMES
    ]


def _lexicon_evidence(
    chunks: list[ChunkIn], lexicon: dict[str, list[str]]
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for name, patterns in lexicon.items():
        for chunk in chunks:
            hit = None
            for sentence in sentences(chunk.text):
                if any(re.search(p, sentence.lower()) for p in patterns) and _applied(
                    sentence, lexicon
                ):
                    hit = sentence
                    break
            if hit:
                out.append({"name": name, **_cite(chunk, hit)})
                break
    return out


# ---------------------------------------------------------------------------
# project profile


def build_profile(chunks: list[ChunkIn]) -> dict[str, Any]:
    full = "\n\n".join(c.text for c in chunks)
    all_words = words(full)
    word_count = len(all_words)
    title = next(
        (s for s in (line.strip() for line in full.splitlines()) if 5 < len(s) < 140),
        "Untitled submission",
    )
    exec_chunk = next(
        (c for c in chunks if re.search(r"executive summary", c.text, re.I)), None
    )
    summary_src = exec_chunk.text if exec_chunk else full
    summary_sents = [s for s in sentences(summary_src) if len(s) > 40][:3]

    quant: list[dict[str, Any]] = []
    for chunk in chunks:
        for sentence in sentences(chunk.text):
            numbers = SIGNIFICANT_NUMBER_RX.findall(sentence)
            if numbers and 30 <= len(sentence) <= 400:
                quant.append(
                    {
                        **_cite(chunk, sentence),
                        "numbers": numbers[:4],
                        "_n": len(numbers),
                    }
                )
    quant.sort(key=lambda q: (-int(q["_n"]), q["offset"]))
    for q in quant:
        q.pop("_n", None)

    counts = Counter(content_tokens(full))
    key_terms = [t for t, _ in counts.most_common(30)][:20]
    lower = full.lower()
    generic_hits = [p for p in GENERIC_PHRASES if p in lower]

    return {
        "title": shorten(title, 140),
        "summary": " ".join(shorten(s, 300) for s in summary_sents),
        "word_count": word_count,
        "section_count": len({c.locator for c in chunks}),
        "problem_statements": _find_sentences(chunks, PROBLEM_RX, 3),
        "frameworks": _lexicon_evidence(chunks, FRAMEWORKS),
        "methods": _lexicon_evidence(chunks, METHODS),
        "quantitative_claims": quant[:6],
        "recommendations": _prioritised(chunks, [STRONG_RECOMMEND_RX, RECOMMEND_RX], 3),
        "implementation": _prioritised(chunks, [STRONG_IMPLEMENT_RX, IMPLEMENT_RX], 3),
        "risks": _find_sentences(chunks, RISK_RX, 2),
        "primary_research": bool(PRIMARY_RX.search(full)),
        "sourced": len(SOURCE_RX.findall(full)),
        "has_executive_summary": exec_chunk is not None,
        "has_conclusion": bool(re.search(r"\bconclusions?\b", lower)),
        "key_terms": key_terms,
        "generic_phrases": generic_hits,
        "keyword_lists": [shorten(x, 200) for x in keyword_lists(chunks)[:5]],
        "injection_phrases": sorted(
            {m.group(0).lower()[:80] for m in INJECTION_RX.finditer(full)}
        )[:5],
        "numbers_count": len(SIGNIFICANT_NUMBER_RX.findall(full)),
        "avg_sentence_words": round(word_count / max(1, len(sentences(full))), 1),
    }


# ---------------------------------------------------------------------------
# viva (adaptive interview)

FOLLOW_UPS: dict[str, str] = {
    "context_ownership": "That's still quite general. Tell me specifically: what "
    "did you personally decide, and what evidence made you choose this problem?",
    "data_provenance": "Please be concrete: name the exact source or survey, the "
    "sample or time period, and one calculation you did yourself.",
    "framework_judgement": "Point to one specific conclusion in your report that "
    "came out of that framework, and one thing the framework failed to capture.",
    "recommendation_tradeoff": "Give me the strongest counter-argument, with a "
    "number attached, and the exact condition under which you would reverse it.",
    "sensitivity": "Walk me through the arithmetic: which input moves, by how "
    "much, and what happens to the outcome metric?",
    "implementation": "Name one owner, one KPI with a target value, and the date "
    "by which you would know the plan is failing.",
    "reflection_contribution": "Be specific about your own contribution versus "
    "teammates and tools (including any AI tools you used).",
}


def _q(item: dict[str, Any]) -> str:
    return str(item["quote"]).rstrip(". ")


CREATIVE_RX = re.compile(r"creativ|original|innovat|novel", re.I)
# Report phrases that show options weighed and an idea of the student's own.
CREATIVITY_SIGNALS = [
    "alternative",
    "alternatives",
    "instead of",
    "we chose",
    "i chose",
    "trade-off",
    "tradeoff",
    "novel",
    "unlike",
    "we tested",
    "i tested",
    "prototype",
    "rejected",
    "our idea",
    "my idea",
]
# Opening and closing questions that check the student did the work.
OWNERSHIP_TOPICS = ("context_ownership", "reflection_contribution")
OWNERSHIP_KEY = "originality_ownership"


def is_creativity_criterion(criterion: CriterionIn) -> bool:
    """A criterion about original ideas, not the viva-verified ownership one."""
    if criterion.key == OWNERSHIP_KEY or "ownership" in criterion.name.lower():
        return False
    return bool(CREATIVE_RX.search(f"{criterion.name} {criterion.description}"))


def _best_sentence(chunks: list[ChunkIn], signals: list[str]) -> dict[str, Any] | None:
    """The submission sentence that matches the most criterion signals."""
    best: tuple[int, dict[str, Any]] | None = None
    for chunk in blank_keyword_lists(chunks):
        for sentence in sentences(chunk.text):
            n_words = len(sentence.split())
            if n_words < 6 or n_words > 70:
                continue
            low = sentence.lower()
            hits = sum(1 for sig in signals if sig and sig in low)
            if hits and (best is None or hits > best[0]):
                best = (hits, _cite(chunk, sentence))
    return best[1] if best else None


def _rubric_topic(
    criterion: CriterionIn, chunks: list[ChunkIn] | None
) -> dict[str, Any]:
    """One viva question for a rubric criterion the core plan does not cover."""
    name = criterion.name.strip() or criterion.key
    anchor = _best_sentence(chunks, _signals_for(criterion)) if chunks else None
    if is_creativity_criterion(criterion):
        lead = (
            f"Your report says: “{_q(anchor)}”. For {name}: "
            if anchor
            else f"For {name}, take the main idea in your submission: "
        )
        return {
            "id": f"rubric:{criterion.key}",
            "criterion_key": criterion.key,
            "prompt": lead + "which alternatives did you consider and reject "
            "before settling on this, and which part of the idea was your own "
            "rather than taken from a source, a classmate or a tool?",
            "challenge": "If you had to make this idea more original, what would "
            "you change and what would that cost you?",
            "probe": "Name one specific alternative you rejected and why, and "
            "say where the starting idea came from.",
            "anchor": anchor,
        }
    return {
        "id": f"rubric:{criterion.key}",
        "criterion_key": criterion.key,
        "prompt": (
            f"Your report says: “{_q(anchor)}”. For {name}, walk me through "
            "how you did this yourself and what you would do differently."
            if anchor
            else f"Your assignment is assessed on {name}. Point me to the part "
            "of your submission that best shows this, explain how you did it, "
            "and say what you would do differently."
        ),
        "challenge": f"What is the weakest part of your work on {name}, and how "
        "would you defend it if your examiner challenged it?",
        "probe": f"Be specific about {name}: name one concrete step you took, "
        "what it showed, and one decision you made yourself.",
        "anchor": anchor,
    }


def plan_viva(
    profile: dict[str, Any],
    criteria: list[CriterionIn] | None = None,
    chunks: list[ChunkIn] | None = None,
) -> list[dict[str, Any]]:
    """Plan the viva. With ``criteria`` the plan follows the assignment's
    own rubric: core questions only for criteria it has, one anchored
    question for every other criterion with marks, highest marks first."""
    plan = _core_plan(profile)
    if criteria is None:
        return plan
    return _fit_to_rubric(plan, criteria, chunks)


def _fit_to_rubric(
    plan: list[dict[str, Any]],
    criteria: list[CriterionIn],
    chunks: list[ChunkIn] | None,
) -> list[dict[str, Any]]:
    marks = {c.key: float(c.max_marks) for c in criteria if c.max_marks > 0}
    viva_keys = [
        c.key for c in criteria if c.evidence_source == "viva" and c.key in marks
    ]
    ownership_key = (
        OWNERSHIP_KEY
        if OWNERSHIP_KEY in marks
        else (viva_keys[0] if viva_keys else None)
    )
    kept: list[dict[str, Any]] = []
    for item in plan:
        if item["id"] in OWNERSHIP_TOPICS:
            # Always asked as an integrity check; tagged to the rubric's
            # ownership criterion when it has one, otherwise to none.
            kept.append(
                {**item, "criterion_key": ownership_key, "integrity_check": True}
            )
        elif item["criterion_key"] in marks:
            kept.append(item)
    covered = {item["criterion_key"] for item in kept}
    for criterion in criteria:
        if criterion.key in marks and criterion.key not in covered:
            kept.append(_rubric_topic(criterion, chunks))
            covered.add(criterion.key)

    opening = [p for p in kept if p["id"] == "context_ownership"]
    closing = [p for p in kept if p["id"] == "reflection_contribution"]
    middle = [p for p in kept if p["id"] not in OWNERSHIP_TOPICS]
    seen: Counter[str] = Counter()
    ranked: list[tuple[int, float, int, dict[str, Any]]] = []
    for index, item in enumerate(middle):
        key = str(item["criterion_key"])
        # Every criterion's first question comes before any second one, and
        # within each round the most-weighted criteria come first, so a short
        # viva never cuts off what the teacher cares about most.
        ranked.append((seen[key], -marks.get(key, 0.0), index, item))
        seen[key] += 1
    ranked.sort(key=lambda r: (r[0], r[1], r[2]))
    return opening + [r[3] for r in ranked] + closing


def _core_plan(profile: dict[str, Any]) -> list[dict[str, Any]]:
    quant = profile.get("quantitative_claims") or []
    frameworks = profile.get("frameworks") or []
    recs = profile.get("recommendations") or []
    problems = profile.get("problem_statements") or []
    impl = profile.get("implementation") or []
    plan: list[dict[str, Any]] = []

    anchor = problems[0] if problems else None
    plan.append(
        {
            "id": "context_ownership",
            "criterion_key": "originality_ownership",
            "prompt": (
                f"Your report frames the problem as: “{_q(anchor)}”. In your "
                "own words, why is this the right problem, and how did you arrive "
                "at it?"
                if anchor
                else "In two or three sentences, what is the core business "
                "problem your project solves, and why did you choose it?"
            ),
            "challenge": "Suppose the client says this isn't their real problem. "
            "What evidence would you show them?",
            "anchor": anchor,
        }
    )
    if quant:
        q = quant[0]
        plan.append(
            {
                "id": "data_provenance",
                "criterion_key": "analysis_evidence",
                "prompt": f"You state: “{_q(q)}”. Where exactly does this "
                "figure come from, and how did you validate it?",
                "challenge": f"If {q['numbers'][0].strip()} were materially wrong, "
                "which of your conclusions would break first?",
                "anchor": q,
            }
        )
    else:
        plan.append(
            {
                "id": "data_provenance",
                "criterion_key": "analysis_evidence",
                "prompt": "Your report has very few quantified claims. What data "
                "did you actually collect or use, and from where?",
                "challenge": "What single number best supports your conclusion?",
                "anchor": None,
            }
        )
    if frameworks:
        f = frameworks[0]
        others = ", ".join(x["name"] for x in frameworks[1:3])
        plan.append(
            {
                "id": "framework_judgement",
                "criterion_key": "structuring_frameworks",
                "prompt": f"You used {f['name']}"
                + (f" (alongside {others})" if others else "")
                + ". Which part of that analysis actually changed your "
                "recommendation, and why that framework over alternatives?",
                "challenge": f"What does {f['name']} systematically miss in "
                "this particular case?",
                "anchor": f,
            }
        )
    else:
        plan.append(
            {
                "id": "framework_judgement",
                "criterion_key": "structuring_frameworks",
                "prompt": "How did you structure the problem before analysing "
                "it? Which framework or issue tree did you use, and why?",
                "challenge": "Is your structure MECE? Name a branch you left out.",
                "anchor": None,
            }
        )
    rec = recs[0] if recs else None
    plan.append(
        {
            "id": "recommendation_tradeoff",
            "criterion_key": "recommendation_implementation",
            "prompt": (
                f"You recommend: “{_q(rec)}”. What is the strongest argument "
                "against this, and why does your recommendation still win?"
                if rec
                else "What exactly do you recommend the organisation do, and "
                "what is the strongest argument against it?"
            ),
            "challenge": "If the budget were halved, what would you cut first?",
            "anchor": rec,
        }
    )
    if len(quant) > 1:
        q2 = quant[1]
        plan.append(
            {
                "id": "sensitivity",
                "criterion_key": "analysis_evidence",
                "prompt": f"Consider: “{_q(q2)}”. If this were 20% worse, "
                "would your recommendation still hold? Walk me through it.",
                "challenge": "What is the break-even value for this assumption?",
                "anchor": q2,
            }
        )
    plan.append(
        {
            "id": "implementation",
            "criterion_key": "recommendation_implementation",
            "prompt": (
                f"On execution you write: “{_q(impl[0])}”. Who owns the first "
                "90 days, and which KPI tells you it is working?"
                if impl
                else "Who would own implementation in the first 90 days, and "
                "which KPI would tell you it is working?"
            ),
            "challenge": "What is the first early-warning signal that the plan "
            "is failing?",
            "anchor": impl[0] if impl else None,
        }
    )
    plan.append(
        {
            "id": "reflection_contribution",
            "criterion_key": "originality_ownership",
            "prompt": "Finally: which parts of this project did you personally "
            "do, which did teammates or tools (including AI tools) do, and what "
            "would you do differently?",
            "challenge": "",
            "anchor": None,
        }
    )
    return plan


def _probe_for(topic_id: str, by_id: dict[str, dict[str, Any]]) -> str:
    return FOLLOW_UPS.get(topic_id) or str(by_id.get(topic_id, {}).get("probe") or "")


def next_question(
    plan: list[dict[str, Any]], turns: list[TurnIn], max_questions: int
) -> dict[str, Any] | None:
    asked = [t for t in turns if t.speaker == "examiner"]
    if len(asked) >= max_questions:
        return None
    answers = [t for t in turns if t.speaker == "student"]
    covered = [t.meta.get("topic_id") for t in asked]
    last_q = asked[-1] if asked else None
    last_a = answers[-1] if answers else None
    analysis = (last_a.meta.get("analysis") or {}) if last_a else {}
    by_id = {p["id"]: p for p in plan}

    # Adaptive rule 1: a thin answer earns one targeted follow-up.
    if (
        last_q is not None
        and last_a is not None
        and analysis.get("thin")
        and not last_q.meta.get("follow_up")
        and _probe_for(str(last_q.meta.get("topic_id")), by_id)
    ):
        topic_id = str(last_q.meta["topic_id"])
        return {
            "topic_id": topic_id,
            "criterion_key": by_id.get(topic_id, {}).get("criterion_key"),
            "follow_up": True,
            "difficulty": "probe",
            "text": _probe_for(topic_id, by_id),
            "reason": "Previous answer was thin or generic; probing the same topic.",
            "anchor": by_id.get(topic_id, {}).get("anchor"),
        }

    remaining = [p for p in plan if p["id"] not in covered]
    if not remaining:
        return None
    slots_left = max_questions - len(asked)
    reflection = next(
        (p for p in remaining if p["id"] == "reflection_contribution"), None
    )
    if reflection is not None and slots_left == 1:
        topic = reflection
    else:
        non_final = [p for p in remaining if p["id"] != "reflection_contribution"]
        topic = non_final[0] if non_final else remaining[0]

    strong = bool(last_a) and float(analysis.get("specificity", 0)) >= 0.65
    if strong and topic.get("challenge") and last_q is not None:
        # Adaptive rule 2: strong answers escalate to a harder variant.
        text = f"{topic['prompt']} {topic['challenge']}"
        difficulty = "challenge"
        reason = "Previous answer was strong; escalating difficulty."
    else:
        text = topic["prompt"]
        difficulty = "core"
        reason = "Next planned topic grounded in the submission."
    return {
        "topic_id": topic["id"],
        "criterion_key": topic.get("criterion_key"),
        "follow_up": False,
        "difficulty": difficulty,
        "text": text,
        "reason": reason,
        "anchor": topic.get("anchor"),
    }


def _shingles(tokens: list[str], n: int = 6) -> set[tuple[str, ...]]:
    return {tuple(tokens[i : i + n]) for i in range(max(0, len(tokens) - n + 1))}


def analyze_answer(
    answer: str,
    question_meta: dict[str, Any],
    profile: dict[str, Any],
    document_text: str,
) -> dict[str, Any]:
    tokens = words(answer)
    wc = len(tokens)
    numbers = len(NUMBER_RX.findall(answer))
    anchor = question_meta.get("anchor") or {}
    reference_terms = set(profile.get("key_terms") or []) | set(
        content_tokens(str(anchor.get("quote", "")))
    )
    answer_terms = set(content_tokens(answer))
    overlap = len(answer_terms & reference_terms)
    grounding = clip(overlap / 6)
    process = len(PROCESS_RX.findall(answer))
    lower = answer.lower()
    generic = [p for p in GENERIC_PHRASES if p in lower]
    hedges = len(HEDGE_RX.findall(answer))
    doc_shingles = _shingles(words(document_text))
    ans_shingles = _shingles(tokens)
    copy_ratio = (
        len(ans_shingles & doc_shingles) / len(ans_shingles) if ans_shingles else 0.0
    )

    specificity = (
        0.25 * clip(wc / 60)
        + 0.2 * clip(numbers / 2)
        + 0.25 * grounding
        + 0.2 * clip(process / 2)
        + (0.1 if not generic else 0.0)
        - 0.08 * min(hedges, 3)
    )
    if copy_ratio > 0.5:
        specificity -= 0.2
    specificity = round(clip(specificity), 2)
    thin = wc < 20 or specificity < 0.4

    flags: list[str] = []
    notes: list[str] = []
    if wc < 20:
        flags.append("very_short")
        notes.append(f"Only {wc} words.")
    if generic:
        flags.append("generic_language")
        notes.append("Generic phrasing: " + ", ".join(f"“{g}”" for g in generic[:3]))
    if copy_ratio > 0.5:
        flags.append("read_from_report")
        notes.append(f"{round(copy_ratio * 100)}% of the answer repeats report text.")
    if grounding < 0.2 and wc >= 20:
        flags.append("ungrounded")
        notes.append("Little connection to the submission's specifics.")
    if hedges >= 2:
        flags.append("hedging")
        notes.append("Frequent hedging / vague qualifiers.")
    if numbers:
        notes.append(f"Uses {numbers} concrete figure(s).")
    if process:
        notes.append(f"{process} first-hand process statement(s) (e.g. “we surveyed”).")
    label = "strong" if specificity >= 0.65 else ("adequate" if not thin else "thin")
    return {
        "specificity": specificity,
        "grounding": round(grounding, 2),
        "word_count": wc,
        "numbers": numbers,
        "process_statements": process,
        "copy_ratio": round(copy_ratio, 2),
        "thin": thin,
        "label": label,
        "flags": flags,
        "notes": notes,
    }


def summarise_viva(turns: list[TurnIn]) -> dict[str, Any]:
    answers = [t for t in turns if t.speaker == "student"]
    analyses = [t.meta.get("analysis") or {} for t in answers]
    if not analyses:
        return {"answers": 0}
    spec = sum(float(a.get("specificity", 0)) for a in analyses) / len(analyses)
    grounding = sum(float(a.get("grounding", 0)) for a in analyses) / len(analyses)
    thin = sum(1 for a in analyses if a.get("thin"))
    flags = Counter(f for a in analyses for f in a.get("flags", []))
    modes = Counter(
        str((t.meta.get("media") or {}).get("mode", "typed")) for t in answers
    )
    # Answers given under a per-student accommodation set by course staff
    # (extra time, typed answers allowed). Shown to faculty, never flagged.
    accommodated = [
        (t.meta.get("media") or {}).get("accommodation")
        for t in answers
        if (t.meta.get("media") or {}).get("accommodation")
    ]
    return {
        "answers": len(analyses),
        "video_answers": modes.get("video", 0),
        "typed_answers": modes.get("typed", 0),
        "avg_specificity": round(spec, 2),
        "avg_grounding": round(grounding, 2),
        "thin_answers": thin,
        "flag_counts": dict(flags),
        "ownership_signal": band(spec),
        "accommodated_answers": len(accommodated),
        "accommodation": accommodated[-1] if accommodated else None,
    }


# ---------------------------------------------------------------------------
# evaluation


def _signals_for(criterion: CriterionIn) -> list[str]:
    if criterion.signals:
        return [s.lower() for s in criterion.signals]
    own = set(content_tokens(f"{criterion.name} {criterion.description}"))
    if is_creativity_criterion(criterion):
        own |= set(CREATIVITY_SIGNALS)
    return sorted(own)


def _retrieve(
    chunks: list[ChunkIn], signals: list[str], limit: int = 3
) -> list[tuple[float, ChunkIn, str]]:
    scored: list[tuple[float, ChunkIn, str]] = []
    for chunk in chunks:
        lower = chunk.text.lower()
        hits = sum(min(3, lower.count(s)) for s in signals)
        if not hits:
            continue
        norm = hits / math.sqrt(len(words(chunk.text)) / 100 + 1)
        best = max(
            sentences(chunk.text),
            key=lambda s: (
                len(s.split()) >= 6,
                sum(1 for sig in signals if sig in s.lower()),
                len(s) > 40,
            ),
            default=chunk.text,
        )
        scored.append((norm, chunk, best))
    scored.sort(key=lambda x: -x[0])
    return scored[:limit]


def _viva_evidence(turns: list[TurnIn], criterion_key: str) -> list[dict[str, Any]]:
    evidence: list[dict[str, Any]] = []
    examiner: dict[int, TurnIn] = {}
    last_q: TurnIn | None = None
    for t in turns:
        if t.speaker == "examiner":
            last_q = t
            continue
        if last_q is None:
            continue
        examiner[t.sequence] = last_q
        if last_q.meta.get("criterion_key") == criterion_key:
            analysis = t.meta.get("analysis") or {}
            evidence.append(
                {
                    "source": "viva",
                    "turn": t.sequence,
                    "question": shorten(last_q.content, 160),
                    "quote": shorten(t.content, 260),
                    "specificity": analysis.get("specificity"),
                    "label": analysis.get("label"),
                }
            )
    return evidence


def _feature_score(
    criterion: CriterionIn,
    profile: dict[str, Any],
    density: float,
) -> tuple[float, list[str], list[str]]:
    key = criterion.key
    strengths: list[str] = []
    gaps: list[str] = []
    if key == "problem_definition":
        has_problem = bool(profile["problem_statements"])
        measurable = any(
            SIGNIFICANT_NUMBER_RX.search(p["quote"])
            for p in profile["problem_statements"]
        )
        score = 0.35 * has_problem + 0.2 * measurable + 0.45 * clip(density / 4)
        if has_problem:
            strengths.append("explicit problem/objective statement")
        else:
            gaps.append("no explicit problem or objective statement")
        if not measurable:
            gaps.append("objective is not quantified")
        return score, strengths, gaps
    if key == "structuring_frameworks":
        n = len(profile["frameworks"])
        base = [0.15, 0.5, 0.68, 0.8][min(n, 3)]
        score = base + 0.2 * clip(density / 6)
        if n:
            strengths.append(
                f"{n} framework(s): "
                + ", ".join(f["name"] for f in profile["frameworks"][:4])
            )
        else:
            gaps.append("no recognisable management framework")
        if profile["section_count"] < 3:
            gaps.append("little visible structure (few sections)")
        return score, strengths, gaps
    if key == "analysis_evidence":
        nums = profile["numbers_count"]
        methods = len(profile["methods"])
        sens = any(m["name"].startswith("Sensitivity") for m in profile["methods"])
        sourced = profile["sourced"] > 0
        score = (
            0.3 * clip(nums / 20)
            + 0.3 * clip(methods / 3)
            + 0.15 * sourced
            + 0.1 * sens
            + 0.15 * profile["primary_research"]
        )
        strengths.append(f"{nums} quantified figures")
        if methods:
            strengths.append(
                "methods: " + ", ".join(m["name"] for m in profile["methods"][:4])
            )
        else:
            gaps.append("no explicit analytical method")
        if not sourced:
            gaps.append("figures are not attributed to sources")
        if not sens:
            gaps.append("no sensitivity / scenario analysis")
        if profile["primary_research"]:
            strengths.append("primary research evident")
        return score, strengths, gaps
    if key == "recommendation_implementation":
        has_rec = bool(profile["recommendations"])
        impl = len(profile["implementation"])
        risk = bool(profile["risks"])
        score = (
            0.35 * has_rec
            + 0.4 * clip(impl / 3)
            + 0.15 * risk
            + 0.1 * clip(density / 5)
        )
        if has_rec:
            strengths.append("clear recommendation")
        else:
            gaps.append("no clear recommendation")
        if impl:
            strengths.append("implementation detail (roadmap/KPIs/owners)")
        else:
            gaps.append("no implementation plan")
        if not risk:
            gaps.append("risks and mitigations not discussed")
        return score, strengths, gaps
    if key == "communication":
        avg = profile["avg_sentence_words"]
        readable = 10 <= avg <= 28
        score = (
            0.3 * profile["has_executive_summary"]
            + 0.2 * profile["has_conclusion"]
            + 0.2 * clip(profile["section_count"] / 5)
            + 0.2 * readable
            + 0.1 * clip(density / 3)
        )
        if profile["has_executive_summary"]:
            strengths.append("executive summary")
        else:
            gaps.append("no executive summary")
        if profile["has_conclusion"]:
            strengths.append("conclusion")
        else:
            gaps.append("no conclusion")
        if not readable:
            gaps.append(f"average sentence length {avg} words")
        return score, strengths, gaps
    # custom criterion: pure evidence density
    score = 0.2 + 0.65 * clip(density / 5)
    if density == 0:
        gaps.append("no passages matched this criterion")
    return score, strengths, gaps


def evaluate(
    criteria: list[CriterionIn],
    chunks: list[ChunkIn],
    profile: dict[str, Any],
    turns: list[TurnIn] | None,
    viva_required: bool,
) -> dict[str, Any]:
    turns = turns or []
    chunks = blank_keyword_lists(chunks)
    viva = summarise_viva(turns)
    has_viva = viva.get("answers", 0) > 0
    short = profile["word_count"] < 400
    results: list[dict[str, Any]] = []

    for criterion in criteria:
        signals = _signals_for(criterion)
        retrieved = _retrieve(chunks, signals)
        density = sum(r[0] for r in retrieved)
        evidence = [_cite(chunk, quote) for _, chunk, quote in retrieved]
        viva_ev = _viva_evidence(turns, criterion.key)
        confidence = "medium"

        if (
            criterion.evidence_source == "viva"
            or criterion.key == "originality_ownership"
        ):
            if has_viva:
                spec = float(viva["avg_specificity"])
                grounding = float(viva["avg_grounding"])
                thin_ratio = viva["thin_answers"] / max(1, viva["answers"])
                score = 0.55 * spec + 0.25 * grounding + 0.2 * (1 - thin_ratio)
                strengths = [f"viva specificity {spec:.2f}, grounding {grounding:.2f}"]
                gaps = (
                    [f"{viva['thin_answers']} thin/generic viva answer(s)"]
                    if viva["thin_answers"]
                    else []
                )
                confidence = "medium" if viva["answers"] >= 4 else "low"
                all_viva = [
                    e
                    for k in {criterion.key, "originality_ownership"}
                    for e in _viva_evidence(turns, k)
                ]
                viva_ev = (
                    all_viva
                    or [
                        {
                            "source": "viva",
                            "turn": t.sequence,
                            "quote": shorten(t.content, 260),
                            "specificity": (t.meta.get("analysis") or {}).get(
                                "specificity"
                            ),
                            "label": (t.meta.get("analysis") or {}).get("label"),
                        }
                        for t in turns
                        if t.speaker == "student"
                    ][:3]
                )
            else:
                score = 0.3 + 0.2 * profile["primary_research"]
                strengths = (
                    ["primary research described"]
                    if profile["primary_research"]
                    else []
                )
                gaps = ["viva not yet completed — ownership unverified"]
                confidence = "low"
        else:
            score, strengths, gaps = _feature_score(criterion, profile, density)
            if short:
                score *= 0.75
                gaps.append("submission is very short")
            confidence = (
                "high"
                if len(evidence) >= 3 and not short
                else ("medium" if evidence else "low")
            )
            # Viva can corroborate or weaken document claims (±10%).
            answered = [e for e in viva_ev if e.get("specificity") is not None]
            if answered:
                avg = sum(float(e["specificity"]) for e in answered) / len(answered)
                score += (avg - 0.5) * 0.2
                (strengths if avg >= 0.5 else gaps).append(
                    "viva "
                    + ("corroborates" if avg >= 0.5 else "did not support")
                    + " this area"
                )

        score = clip(score)
        marks = round(score * criterion.max_marks * 2) / 2
        level = band(score)
        rationale = f"{level}. "
        if strengths:
            rationale += "Strengths: " + "; ".join(strengths) + ". "
        if gaps:
            rationale += "Gaps: " + "; ".join(gaps) + "."
        results.append(
            {
                "criterion_id": criterion.id,
                "key": criterion.key,
                "name": criterion.name,
                "recommended_marks": marks,
                "max_marks": criterion.max_marks,
                "score": round(score, 3),
                "level": level,
                "confidence": confidence,
                "rationale": rationale.strip(),
                "evidence": evidence + viva_ev[:3],
            }
        )

    integrity = assess_integrity(profile, viva, viva_required, has_viva)
    total = sum(r["recommended_marks"] for r in results)
    max_total = sum(r["max_marks"] for r in results)
    strongest = max(results, key=lambda r: r["score"], default=None)
    weakest = min(results, key=lambda r: r["score"], default=None)
    summary = (
        f"Recommended {total:g}/{max_total:g}. "
        + (
            f"Strongest: {strongest['name']} ({strongest['level']}). "
            if strongest
            else ""
        )
        + (f"Weakest: {weakest['name']} ({weakest['level']}). " if weakest else "")
        + f"Integrity risk: {integrity['risk']}. "
        + ("Includes viva evidence." if has_viva else "Document-only; viva pending.")
    )
    return {
        "criteria": results,
        "total": total,
        "max_total": max_total,
        "summary": summary,
        "integrity": integrity,
        "viva": viva,
    }


def assess_integrity(
    profile: dict[str, Any],
    viva: dict[str, Any],
    viva_required: bool,
    has_viva: bool,
) -> dict[str, Any]:
    flags: list[dict[str, str]] = []
    wc = max(1, profile["word_count"])
    generic = profile["generic_phrases"]
    if len(generic) * 1000 / wc >= 2 or len(generic) >= 4:
        flags.append(
            {
                "code": "generic_language",
                "severity": "medium",
                "message": "High density of boilerplate phrasing often seen in "
                "unedited AI-generated text ("
                + ", ".join(f"“{g}”" for g in generic[:4])
                + "). Not proof of misconduct.",
            }
        )
    injected = profile.get("injection_phrases") or []
    if injected:
        flags.append(
            {
                "code": "instruction_text",
                "severity": "medium",
                "message": "The submission contains text addressed to an automated "
                "grader ("
                + ", ".join(f"“{x}”" for x in injected[:3])
                + "). ALITA ignores it; worth a look.",
            }
        )
    lists = profile.get("keyword_lists") or []
    if lists:
        flags.append(
            {
                "code": "keyword_lists",
                "severity": "low",
                "message": f"{len(lists)} sentence(s) list 4+ frameworks/methods "
                "without applying them; listed names earned no credit.",
            }
        )
    hidden = int(profile.get("hidden_text_chars") or 0)
    if hidden:
        flags.append(
            {
                "code": "hidden_text",
                "severity": "medium",
                "message": f"{hidden} characters of hidden, white or near-invisible "
                "text were found in the document and excluded from evaluation.",
            }
        )
    if profile["word_count"] < 400:
        flags.append(
            {
                "code": "short_submission",
                "severity": "medium",
                "message": f"Only {profile['word_count']} words extracted.",
            }
        )
    if profile["numbers_count"] >= 5 and profile["sourced"] == 0:
        flags.append(
            {
                "code": "unsourced_figures",
                "severity": "low",
                "message": "Many figures but no attributed sources.",
            }
        )
    if viva_required and not has_viva:
        flags.append(
            {
                "code": "viva_pending",
                "severity": "low",
                "message": "Viva not completed; ownership is unverified.",
            }
        )
    if has_viva:
        thin = int(viva.get("thin_answers", 0))
        if thin >= 2:
            flags.append(
                {
                    "code": "thin_viva_answers",
                    "severity": "high",
                    "message": f"{thin} of {viva['answers']} viva answers were thin "
                    "or generic. Recommend a live follow-up viva.",
                }
            )
        elif thin == 1:
            flags.append(
                {
                    "code": "thin_viva_answers",
                    "severity": "medium",
                    "message": "One viva answer was thin or generic.",
                }
            )
        fc = viva.get("flag_counts", {})
        if fc.get("read_from_report"):
            flags.append(
                {
                    "code": "read_from_report",
                    "severity": "medium",
                    "message": "Some answers largely repeat report text verbatim.",
                }
            )
        no_speech = int(fc.get("no_speech_detected", 0))
        if no_speech:
            flags.append(
                {
                    "code": "no_speech_detected",
                    "severity": "medium" if no_speech == 1 else "high",
                    "message": f"No speech was detected in {no_speech} recorded "
                    "answer(s), even after a re-record prompt.",
                }
            )
        off_cam = int(fc.get("face_not_visible", 0))
        if off_cam:
            flags.append(
                {
                    "code": "face_not_visible",
                    "severity": "medium",
                    "message": f"A face was visible in under half of the sampled "
                    f"frames for {off_cam} answer(s) (local face-presence check, "
                    "not identity verification). Watch the recording.",
                }
            )
        measured = {
            "check_code_not_heard": (
                "medium",
                "The spoken check code shown with the question was not heard in "
                "{n} answer(s). Pre-recorded or replayed clips cannot know the "
                "code; an honest student may simply have forgotten. Watch the clip.",
            ),
            "video_static": (
                "high",
                "The video barely changed between frames in {n} answer(s) "
                "(a still image or frozen feed, not a live camera).",
            ),
            "long_delay_before_answer": (
                "low",
                "{n} answer(s) were given more than 10 minutes after the "
                "question was shown (time to prepare or consult).",
            ),
            "transcript_from_browser": (
                "low",
                "{n} transcript(s) came from the browser, not the server's "
                "speech-to-text, so the text was not verified against the audio.",
            ),
        }
        for code, (sev, msg) in measured.items():
            n = int(fc.get(code, 0))
            if n:
                flags.append(
                    {"code": code, "severity": sev, "message": msg.format(n=n)}
                )
        typed = int(fc.get("typed_fallback", 0))
        if typed:
            flags.append(
                {
                    "code": "typed_fallback",
                    "severity": "medium" if typed >= 2 else "low",
                    "message": f"{typed} answer(s) were typed instead of recorded "
                    "on camera (student-reported device problem).",
                }
            )
        if float(viva.get("avg_grounding", 1)) < 0.2:
            flags.append(
                {
                    "code": "viva_ungrounded",
                    "severity": "medium",
                    "message": "Viva answers rarely referenced the submission's "
                    "own specifics.",
                }
            )
    notes: list[dict[str, Any]] = []
    if has_viva and int(viva.get("accommodated_answers") or 0):
        acc = viva.get("accommodation") or {}
        parts = []
        mult = float(acc.get("time_multiplier") or 1.0)
        if mult != 1.0:
            parts.append(f"{mult:g}x time on each answer")
        if acc.get("typed_allowed"):
            parts.append("typed answers allowed without a reason")
        notes.append(
            {
                "code": "accommodation_applied",
                "message": f"{viva['accommodated_answers']} answer(s) were given "
                "under an accommodation set by course staff"
                + (f" ({'; '.join(parts)})" if parts else "")
                + ". This is not an integrity signal.",
            }
        )
    severities = {f["severity"] for f in flags}
    risk = (
        "high"
        if "high" in severities
        else ("medium" if "medium" in severities else "low")
    )
    return {
        "risk": risk,
        "flags": flags,
        "notes": notes,
        "disclaimer": "Signals for human review only. ALITA never makes a "
        "misconduct finding.",
    }
