"""Sample MBA submissions used by the demo seed and tests (fictional)."""

STRONG_REPORT = """\
# Millet Mornings: Entering Tier-2 Eastern India with a D2C Millet Snack Brand

## Executive Summary

We recommend that Millet Mornings enter Ranchi and Jamshedpur through a
quick-commerce-first launch, targeting 18–30 year-old urban professionals,
and reach ₹2.4 crore annual revenue run-rate within 18 months. Our survey of
212 respondents shows 41% would switch from biscuits to a millet snack at a
price premium of up to 15%. Unit economics turn positive at a contribution
margin of 23% once monthly orders exceed 9,500.

## Problem Statement and Objectives

The business problem is whether a Bengaluru-based D2C millet snack brand
should expand into Tier-2 eastern Indian cities, and if so, how. The objective
of this project is to size the opportunity, choose a target segment, and design
a 12-month go-to-market plan that achieves break-even within 4 quarters. Scope
excludes modern trade and exports; key stakeholders are the founders, the
Series A investors and quick-commerce partners.

## Approach and Frameworks

We structured the problem as an issue tree with three MECE branches: is the
market attractive, can we win, and can we make money. We used PESTEL to scan
the macro context and Porter's Five Forces to assess industry attractiveness.
The Five Forces analysis showed that buyer power is high because switching
costs are near zero, which implies that our recommendation must rely on
habit-forming subscription packs rather than one-off discounts. We then
applied STP (segmentation, targeting and positioning) to the survey data.

## Market Sizing and Data

Source: IBEF and company filings put the Indian packaged snacks market at
₹42,000 crore, growing at a CAGR of 9.6%. We triangulated a top-down estimate
with a bottom-up estimate. Bottom-up, Ranchi and Jamshedpur have roughly
6.1 lakh urban households in our target income band; at 8% trial and 2.1 packs
per month, the serviceable market is about ₹31 crore.

We conducted a primary survey (n = 212) across Ranchi and Jamshedpur between
14 and 28 September, and we interviewed 11 kirana owners and 3 dark-store
managers. 41% of respondents said they would switch; willingness to pay fell
sharply above a 15% premium. A regression of purchase intent on price premium
and health consciousness gave a coefficient of -0.38 for premium (p-value
0.01).

## Unit Economics and Sensitivity Analysis

At an average order value of ₹349 and a CAC of ₹180, payback is 2.6 orders.
Contribution margin is 23% after quick-commerce commissions of 18%. Sensitivity
analysis: if commissions rise to 25%, contribution margin falls to 14% and
break-even moves from 9,500 to 15,200 monthly orders; if CAC is 30% higher,
payback extends to 3.4 orders. NPV of the 3-year plan is ₹1.1 crore at a 14%
discount rate, with an IRR of 31%.

## Recommendation

We recommend a quick-commerce-first launch in Ranchi in Q1 followed by
Jamshedpur in Q2, positioned as a "desk snack for working professionals",
priced at a 12% premium to premium biscuits. The trade-off is lower margin
versus own-website orders, but quick commerce gives faster trial.

## Implementation Roadmap and KPIs

Phase 1 (months 1–3): pilot with 2 dark-store partners, owner: growth lead,
budget ₹38 lakh. Phase 2 (months 4–6): subscription packs and campus
sampling. Phase 3 (months 7–12): expand to modern trade only if repeat rate
exceeds 32%. KPIs: repeat purchase rate, CAC, contribution margin per order,
and monthly orders versus the 9,500 break-even line.

## Risks and Mitigation

Key risks are commission increases, copycat private labels and supply
volatility in ragi prices. Mitigation: negotiate a 12-month commission lock,
build brand through content, and hedge ragi procurement with two FPO
suppliers.

## Conclusion

Tier-2 eastern India is attractive and winnable for Millet Mornings if the
launch is disciplined on unit economics and habit-building.
"""

GENERIC_REPORT = """# Strategic Analysis of the FMCG Sector

## Introduction

In today's fast-paced business environment, the FMCG sector plays a crucial
role in the economy. It is important to note that the ever-evolving landscape
of consumer preferences requires a holistic approach. This report delves into
the various factors that shape the industry.

## Analysis

Companies must navigate the complexities of the market and leverage synergies
to unlock the potential of new segments. A wide range of factors such as
competition, technology and regulation are multifaceted. In the realm of
marketing, digital channels are a game-changer and cutting-edge brands are
growing seamlessly. SWOT analysis shows strengths, weaknesses, opportunities
and threats for firms in the sector.

## Recommendations

Firms should focus on innovation and customer centricity. A robust framework
for growth is a testament to good management.

## Conclusion

In conclusion, it can be said that the FMCG sector has a bright future and
companies should adapt to change.
"""

STRONG_VIVA_ANSWERS = [
    "I picked this because during my summer internship at a Bengaluru snack "
    "start-up the founders were debating Tier-2 expansion and nobody had the "
    "numbers. We interviewed 11 kirana owners in Ranchi first, and I realised "
    "the real question was not demand but whether quick commerce economics "
    "work at a ₹349 order value, so I reframed the problem around break-even "
    "within 4 quarters.",
    "The 41% comes from our own survey of 212 respondents; I designed the "
    "questionnaire on Google Forms and we collected it at two malls and three "
    "office parks between 14 and 28 September. I cleaned out 19 incomplete "
    "responses and cross-checked the switching intent against the regression "
    "on price premium, which gave -0.38.",
    "Porter's Five Forces mattered most because buyer power came out high: "
    "switching costs are near zero, so I decided discounts would not build "
    "loyalty and we moved to subscription packs. The framework misses "
    "platform dependence on quick commerce, which is why I added the "
    "commission sensitivity.",
    "The strongest counter-argument is that a 18% commission could go to 25%; "
    "then contribution margin drops to 14% and break-even moves to 15,200 "
    "orders. We would still win because the subscription packs lift repeat "
    "rate, but I would reverse the plan if repeat stays below 32% after the "
    "pilot.",
    "If CAC were 20% worse, about ₹216, payback goes from 2.6 to roughly 3.1 "
    "orders. I computed it in our model; the recommendation holds but Phase 3 "
    "would be delayed by one quarter.",
    "I personally built the unit economics model and ran the survey analysis; "
    "my teammate did the PESTEL scan. I used ChatGPT only to proof-read the "
    "executive summary. I would redo the sampling because malls over-represent "
    "higher-income buyers.",
]

THIN_VIVA_ANSWERS = [
    "The FMCG sector is very important and it plays a crucial role.",
    "We used various sources and data from the internet.",
    "SWOT is a good framework.",
    "I think generally companies should innovate, it depends.",
    "Not sure, basically the team did it.",
    "Many things, etc.",
]
