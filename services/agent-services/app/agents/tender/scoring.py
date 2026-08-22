"""Deterministic tender maths.

Everything a client could be argued with about — preference points, CIDB
eligibility, whether a bid is even open — is computed here in plain Python, not
by the model. The model reads unstructured bid documents and writes prose; it
does not decide arithmetic that a procurement officer can check.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

RULES_PATH = Path(__file__).resolve().parents[2] / "data" / "tender_rules.yaml"

# "5CE", "6 GB", "7CEPE", "3SF PE"
CIDB_RE = re.compile(r"^\s*(\d)\s*([A-Z]{2})\s*(PE|SE)?\s*$", re.IGNORECASE)


@lru_cache(maxsize=1)
def load_rules() -> dict[str, Any]:
    with RULES_PATH.open() as fh:
        return yaml.safe_load(fh)


# ─────────────────────────────────────────────────────────────────────────────
# CIDB
# ─────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class CidbGrading:
    grade: int
    works_class: str
    potentially_emerging: bool = False

    def __str__(self) -> str:
        suffix = "PE" if self.potentially_emerging else ""
        return f"{self.grade}{self.works_class}{suffix}"


def parse_cidb(value: str | None) -> CidbGrading | None:
    """Parse a CIDB designation. Returns None when it cannot be read."""
    if not value:
        return None
    match = CIDB_RE.match(value)
    if not match:
        return None
    grade, works_class, suffix = match.groups()
    return CidbGrading(
        grade=int(grade),
        works_class=works_class.upper(),
        potentially_emerging=bool(suffix and suffix.upper() == "PE"),
    )


@dataclass
class CidbCheck:
    eligible: bool | None  # None == could not determine
    reason: str
    pe_uplift_possible: bool = False


def cidb_eligibility(contractor: str | None, required: str | None) -> CidbCheck:
    """Compare a contractor's grading against a tender's requirement.

    An unreadable or absent value returns ``eligible=None`` — "we could not
    check" is a materially different answer from "you do not qualify", and
    conflating the two either loses a client a bid or wastes a week on one.
    """
    req = parse_cidb(required)
    if req is None:
        return CidbCheck(eligible=None, reason="tender states no readable CIDB requirement")

    held = parse_cidb(contractor)
    if held is None:
        return CidbCheck(
            eligible=None,
            reason=f"tender requires {req}, but no CIDB grading is on file for this company",
        )

    if held.works_class != req.works_class:
        return CidbCheck(
            eligible=False,
            reason=(
                f"tender requires class {req.works_class}, "
                f"company is registered for {held.works_class}"
            ),
        )

    if held.grade >= req.grade:
        return CidbCheck(eligible=True, reason=f"{held} meets the required {req}")

    if held.potentially_emerging and held.grade + 1 >= req.grade:
        return CidbCheck(
            eligible=None,
            reason=(
                f"{held} is one grade below the required {req}, but the Potentially "
                "Emerging status may allow it on a qualifying project — confirm with the buyer"
            ),
            pe_uplift_possible=True,
        )

    return CidbCheck(
        eligible=False, reason=f"{held} is below the required {req} for this class of works"
    )


# ─────────────────────────────────────────────────────────────────────────────
# Preference points
# ─────────────────────────────────────────────────────────────────────────────


@dataclass
class PreferencePoints:
    system: str
    price_points: Decimal
    specific_goal_points: Decimal
    total: Decimal
    goal_points_are_estimated: bool
    basis: str


def choose_preference_system(estimated_value_cents: int | None) -> str:
    """80/20 at or below the regulated threshold, 90/10 above it."""
    rules = load_rules()["preference"]
    if estimated_value_cents is None:
        return "80/20"  # the overwhelming majority of SME-scale tenders
    return "80/20" if estimated_value_cents <= rules["threshold_rand_value_cents"] else "90/10"


def price_points(
    our_price_cents: int, lowest_price_cents: int, system: str = "80/20"
) -> Decimal:
    """Preferential Procurement Regulations price formula.

        Ps = MaxPricePoints * (1 - (Pt - Pmin) / Pmin)

    where Pt is our price and Pmin the lowest acceptable tender. Scored against
    an *assumed* lowest price this is a planning tool, not a prediction — the
    real Pmin is only known at the opening.
    """
    if lowest_price_cents <= 0:
        raise ValueError("lowest acceptable tender price must be positive")

    rules = load_rules()["preference"]["systems"]
    if system not in rules:
        raise ValueError(f"unknown preference system {system!r}")

    max_points = Decimal(rules[system]["price_points"])
    pt = Decimal(our_price_cents)
    pmin = Decimal(lowest_price_cents)
    points = max_points * (Decimal(1) - (pt - pmin) / pmin)
    # A tender priced far above the lowest can score negative on the formula;
    # in practice it simply loses, so we floor at zero for readability.
    points = max(points, Decimal(0))
    return points.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def estimate_preference_points(
    *,
    our_price_cents: int,
    assumed_lowest_price_cents: int,
    estimated_value_cents: int | None = None,
    system: str | None = None,
    stated_goal_points: float | None = None,
    bbbee_level: int | None = None,
) -> PreferencePoints:
    """Full points estimate for a bid.

    ``stated_goal_points`` is what the bid document actually awards this bidder
    for the buyer's specific goals. When the client has read it off SBD6.1 we
    use it. When they have not, we fall back to the legacy B-BBEE level table
    and mark the result estimated — under the 2022 Regulations each organ of
    state sets its own specific goals, so a B-BBEE-derived number is an
    informed guess and must be labelled as one.
    """
    system = system or choose_preference_system(estimated_value_cents)
    rules = load_rules()["preference"]
    ps = price_points(our_price_cents, assumed_lowest_price_cents, system)

    if stated_goal_points is not None:
        cap = Decimal(rules["systems"][system]["specific_goal_points"])
        goal = min(Decimal(str(stated_goal_points)), cap)
        estimated = False
        basis = "specific goal points read from the bid document"
    elif bbbee_level is not None:
        table = rules["bbbee_level_points_estimate"][system]
        goal = Decimal(table.get(bbbee_level, 0))
        estimated = True
        basis = (
            f"estimated from B-BBEE level {bbbee_level} using the legacy table — "
            "the buyer's actual specific goals must be read off SBD6.1"
        )
    else:
        goal = Decimal(0)
        estimated = True
        basis = "no B-BBEE level or stated goal points available; goal points assumed zero"

    return PreferencePoints(
        system=system,
        price_points=ps,
        specific_goal_points=goal,
        total=(ps + goal).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        goal_points_are_estimated=estimated,
        basis=basis,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Fit scoring
# ─────────────────────────────────────────────────────────────────────────────

DEFAULT_WEIGHTS = {
    "category": 30,
    "capability": 20,
    "geography": 15,
    "value_fit": 15,
    "time_to_prepare": 10,
    "track_record": 10,
}

# Below this many working hours to closing, an SME realistically cannot
# assemble a compliant bid pack from scratch.
MIN_PREP_HOURS = 48


@dataclass
class FitInput:
    tender_category: str | None
    tender_province: str | None
    tender_value_cents: int | None
    closing_at: datetime | None
    briefing_at: datetime | None
    briefing_compulsory: bool
    required_cidb: str | None

    company_categories: list[str] = field(default_factory=list)
    company_provinces: list[str] = field(default_factory=list)
    company_cidb: str | None = None
    max_contract_value_cents: int | None = None
    min_contract_value_cents: int | None = None
    past_wins_in_category: int = 0
    csd_registered: bool = False
    tax_compliant: bool = False


@dataclass
class FitResult:
    score: int
    disqualifiers: list[str]
    strengths: list[str]
    gaps: list[str]
    breakdown: dict[str, int]
    cidb: CidbCheck


def _tokens(value: str | None) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", (value or "").lower()) if len(t) > 2}


def score_fit(data: FitInput, *, now: datetime | None = None, weights: dict | None = None) -> FitResult:
    """Score how well a tender matches a company, 0-100.

    Disqualifiers are reported separately from the score. A tender that closed
    yesterday is not "low fit" — it is unavailable, and saying so plainly is
    what stops a client wasting a day on it.
    """
    now = now or datetime.now(UTC)
    weights = {**DEFAULT_WEIGHTS, **(weights or {})}
    disqualifiers: list[str] = []
    strengths: list[str] = []
    gaps: list[str] = []
    breakdown: dict[str, int] = {}

    # ── hard blocks ────────────────────────────────────────────────────────
    if data.closing_at is not None:
        closing = data.closing_at if data.closing_at.tzinfo else data.closing_at.replace(tzinfo=UTC)
        if closing <= now:
            disqualifiers.append("tender has already closed")
        elif closing - now < timedelta(hours=MIN_PREP_HOURS):
            gaps.append(
                f"closes in under {MIN_PREP_HOURS}h — only viable if the bid pack is already current"
            )

    if data.briefing_compulsory and data.briefing_at is not None:
        briefing = (
            data.briefing_at if data.briefing_at.tzinfo else data.briefing_at.replace(tzinfo=UTC)
        )
        if briefing < now:
            disqualifiers.append("compulsory briefing session has already taken place")

    if not data.csd_registered:
        disqualifiers.append("not registered on the Central Supplier Database")
    if not data.tax_compliant:
        disqualifiers.append("SARS Tax Compliance Status is not confirmed")

    cidb = cidb_eligibility(data.company_cidb, data.required_cidb)
    if cidb.eligible is False:
        disqualifiers.append(f"CIDB: {cidb.reason}")
    elif cidb.eligible is None and data.required_cidb:
        gaps.append(f"CIDB: {cidb.reason}")

    # ── category ───────────────────────────────────────────────────────────
    tender_tokens = _tokens(data.tender_category)
    company_tokens: set[str] = set()
    for c in data.company_categories:
        company_tokens |= _tokens(c)
    overlap = tender_tokens & company_tokens

    if not tender_tokens or not company_tokens:
        breakdown["category"] = weights["category"] // 2
        gaps.append("category could not be compared — check the scope manually")
    elif overlap:
        ratio = len(overlap) / len(tender_tokens)
        breakdown["category"] = round(weights["category"] * min(1.0, 0.5 + ratio / 2))
        strengths.append(f"scope overlaps your stated categories ({', '.join(sorted(overlap))})")
    else:
        breakdown["category"] = 0
        gaps.append("scope does not match any category on your company profile")

    # ── capability (CIDB or, outside construction, category depth) ─────────
    if cidb.eligible is True:
        breakdown["capability"] = weights["capability"]
        strengths.append(f"CIDB grading {data.company_cidb} meets the requirement")
    elif cidb.eligible is None and not data.required_cidb:
        breakdown["capability"] = weights["capability"] if overlap else weights["capability"] // 2
    else:
        breakdown["capability"] = 0

    # ── geography ──────────────────────────────────────────────────────────
    provinces = {p.strip().lower() for p in data.company_provinces if p}
    if not data.tender_province or not provinces:
        breakdown["geography"] = weights["geography"] // 2
    elif data.tender_province.strip().lower() in provinces or "national" in provinces:
        breakdown["geography"] = weights["geography"]
        strengths.append(f"you operate in {data.tender_province}")
    else:
        breakdown["geography"] = 0
        gaps.append(
            f"{data.tender_province} is outside your stated operating areas — "
            "delivery cost and local content scoring will both suffer"
        )

    # ── value fit ──────────────────────────────────────────────────────────
    value = data.tender_value_cents
    if value is None:
        breakdown["value_fit"] = weights["value_fit"] // 2
        gaps.append("tender value not published — size the opportunity before committing")
    else:
        too_big = data.max_contract_value_cents and value > data.max_contract_value_cents
        too_small = data.min_contract_value_cents and value < data.min_contract_value_cents
        if too_big:
            breakdown["value_fit"] = 0
            gaps.append(
                f"R{value / 100:,.0f} is above the largest contract you have said you can "
                "deliver — consider a joint venture"
            )
        elif too_small:
            breakdown["value_fit"] = weights["value_fit"] // 3
            gaps.append(f"R{value / 100:,.0f} is below your usual contract size")
        else:
            breakdown["value_fit"] = weights["value_fit"]

    # ── time to prepare ────────────────────────────────────────────────────
    if data.closing_at is None:
        breakdown["time_to_prepare"] = weights["time_to_prepare"] // 2
    else:
        closing = data.closing_at if data.closing_at.tzinfo else data.closing_at.replace(tzinfo=UTC)
        hours = max((closing - now).total_seconds() / 3600, 0)
        if hours >= 14 * 24:
            breakdown["time_to_prepare"] = weights["time_to_prepare"]
        elif hours >= 7 * 24:
            breakdown["time_to_prepare"] = round(weights["time_to_prepare"] * 0.7)
        elif hours >= MIN_PREP_HOURS:
            breakdown["time_to_prepare"] = round(weights["time_to_prepare"] * 0.4)
        else:
            breakdown["time_to_prepare"] = 0

    # ── track record ───────────────────────────────────────────────────────
    wins = data.past_wins_in_category
    breakdown["track_record"] = min(weights["track_record"], wins * 4)
    if wins >= 3:
        strengths.append(f"{wins} comparable awards already on record for the reference section")
    elif wins == 0:
        gaps.append("no comparable award on file — references will be the weakest part of the bid")

    score = min(100, sum(breakdown.values()))
    if disqualifiers:
        score = 0

    return FitResult(
        score=score,
        disqualifiers=disqualifiers,
        strengths=strengths,
        gaps=gaps,
        breakdown=breakdown,
        cidb=cidb,
    )


def required_documents(*, is_construction: bool, has_local_content: bool) -> list[dict]:
    """Baseline compliance pack. The bid document is always authoritative."""
    rules = load_rules()
    docs: list[dict] = []

    for form in rules["sbd_forms"]:
        if form["always_required"]:
            docs.append({"code": form["code"], "name": form["name"], "blocking": True})
        elif form["code"] == "SBD6.2" and has_local_content:
            docs.append({"code": form["code"], "name": form["name"], "blocking": True})

    for doc in rules["supporting_documents"]:
        if doc["code"] == "CIDB" and not is_construction:
            continue
        docs.append({"code": doc["code"], "name": doc["name"], "blocking": doc["blocking"]})

    return docs
