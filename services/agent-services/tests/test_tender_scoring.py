"""Tender arithmetic. A client's procurement officer can check these by hand,
so they have to be right."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.agents.tender.scoring import (
    FitInput,
    cidb_eligibility,
    choose_preference_system,
    estimate_preference_points,
    parse_cidb,
    price_points,
    required_documents,
    score_fit,
)

NOW = datetime(2026, 8, 22, 9, 0, tzinfo=UTC)


# ── CIDB ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "raw,grade,cls,pe",
    [("5CE", 5, "CE", False), ("6 GB", 6, "GB", False), ("4CEPE", 4, "CE", True)],
)
def test_parses_cidb_designations(raw, grade, cls, pe):
    parsed = parse_cidb(raw)
    assert (parsed.grade, parsed.works_class, parsed.potentially_emerging) == (grade, cls, pe)


def test_unparseable_grading_returns_none():
    assert parse_cidb("grade five civil") is None
    assert parse_cidb(None) is None


def test_higher_grade_in_the_same_class_qualifies():
    assert cidb_eligibility("6CE", "5CE").eligible is True


def test_lower_grade_does_not_qualify():
    assert cidb_eligibility("4CE", "5CE").eligible is False


def test_wrong_class_of_works_does_not_qualify():
    check = cidb_eligibility("6GB", "5CE")
    assert check.eligible is False
    assert "class" in check.reason


def test_potentially_emerging_one_grade_below_is_flagged_not_refused():
    """The uplift may apply on a qualifying project. Refusing outright would
    cost the client a bid they were entitled to."""
    check = cidb_eligibility("4CEPE", "5CE")
    assert check.eligible is None
    assert check.pe_uplift_possible is True


def test_missing_data_is_cannot_verify_rather_than_disqualified():
    assert cidb_eligibility(None, "5CE").eligible is None
    assert cidb_eligibility("6CE", None).eligible is None


# ── Preference points ───────────────────────────────────────────────────────


def test_matching_the_lowest_price_scores_full_price_points():
    assert price_points(1_000_000, 1_000_000, "80/20") == Decimal("80.00")
    assert price_points(1_000_000, 1_000_000, "90/10") == Decimal("90.00")


def test_price_formula_matches_the_regulation():
    # Ps = 80 * (1 - (Pt - Pmin)/Pmin); 10% above lowest -> 72.
    assert price_points(1_100_000, 1_000_000, "80/20") == Decimal("72.00")
    assert price_points(1_100_000, 1_000_000, "90/10") == Decimal("81.00")


def test_price_points_floor_at_zero():
    """A wildly overpriced bid simply loses; a negative score reads as a bug."""
    assert price_points(10_000_000, 1_000_000, "80/20") == Decimal("0.00")


def test_zero_lowest_price_is_rejected_rather_than_dividing_by_zero():
    with pytest.raises(ValueError):
        price_points(1_000_000, 0)


def test_system_switches_at_the_regulated_threshold():
    assert choose_preference_system(4_999_999_999) == "80/20"   # just under R50m
    assert choose_preference_system(5_000_000_000) == "80/20"   # exactly R50m
    assert choose_preference_system(5_000_000_001) == "90/10"   # above R50m


def test_stated_goal_points_are_used_and_not_marked_estimated():
    estimate = estimate_preference_points(
        our_price_cents=1_000_000,
        assumed_lowest_price_cents=1_000_000,
        stated_goal_points=18,
    )
    assert estimate.total == Decimal("98.00")
    assert estimate.goal_points_are_estimated is False


def test_stated_goal_points_are_capped_at_the_system_maximum():
    estimate = estimate_preference_points(
        our_price_cents=1_000_000, assumed_lowest_price_cents=1_000_000, stated_goal_points=99
    )
    assert estimate.specific_goal_points == Decimal("20")


def test_bbbee_fallback_is_always_labelled_an_estimate():
    """Under the 2022 Regulations the buyer sets its own specific goals, so a
    B-BBEE-derived number is a guess and the client must be told so."""
    estimate = estimate_preference_points(
        our_price_cents=1_000_000, assumed_lowest_price_cents=1_000_000, bbbee_level=1
    )
    assert estimate.goal_points_are_estimated is True
    assert "SBD6.1" in estimate.basis


def test_no_goal_information_assumes_zero_rather_than_inventing_points():
    estimate = estimate_preference_points(
        our_price_cents=1_000_000, assumed_lowest_price_cents=1_000_000
    )
    assert estimate.specific_goal_points == Decimal("0")
    assert estimate.goal_points_are_estimated is True


# ── Fit scoring ─────────────────────────────────────────────────────────────


def _fit(**overrides) -> FitInput:
    base = dict(
        tender_category="Construction of municipal water reticulation",
        tender_province="Gauteng",
        tender_value_cents=450_000_000,
        closing_at=NOW + timedelta(days=21),
        briefing_at=NOW + timedelta(days=5),
        briefing_compulsory=True,
        required_cidb="5CE",
        company_categories=["civil construction", "water reticulation"],
        company_provinces=["Gauteng"],
        company_cidb="6CE",
        max_contract_value_cents=800_000_000,
        min_contract_value_cents=50_000_000,
        past_wins_in_category=4,
        csd_registered=True,
        tax_compliant=True,
    )
    base.update(overrides)
    return FitInput(**base)


def test_a_well_matched_tender_scores_high():
    result = score_fit(_fit(), now=NOW)
    assert result.score >= 80
    assert not result.disqualifiers


def test_a_closed_tender_is_disqualified_not_merely_low_scoring():
    result = score_fit(_fit(closing_at=NOW - timedelta(days=1)), now=NOW)
    assert "tender has already closed" in result.disqualifiers
    assert result.score == 0


def test_a_missed_compulsory_briefing_disqualifies():
    result = score_fit(_fit(briefing_at=NOW - timedelta(days=2)), now=NOW)
    assert any("briefing" in d for d in result.disqualifiers)


def test_an_optional_briefing_in_the_past_does_not_disqualify():
    result = score_fit(
        _fit(briefing_at=NOW - timedelta(days=2), briefing_compulsory=False), now=NOW
    )
    assert not result.disqualifiers


@pytest.mark.parametrize("field", ["csd_registered", "tax_compliant"])
def test_missing_mandatory_registrations_disqualify(field):
    result = score_fit(_fit(**{field: False}), now=NOW)
    assert result.disqualifiers
    assert result.score == 0


def test_insufficient_cidb_grade_disqualifies():
    result = score_fit(_fit(company_cidb="3CE"), now=NOW)
    assert any("CIDB" in d for d in result.disqualifiers)


def test_a_tender_beyond_delivery_capacity_scores_zero_on_value_and_says_why():
    result = score_fit(_fit(tender_value_cents=2_000_000_000), now=NOW)
    assert result.breakdown["value_fit"] == 0
    assert any("joint venture" in g for g in result.gaps)


def test_out_of_province_work_is_flagged_but_not_disqualifying():
    result = score_fit(_fit(tender_province="Limpopo"), now=NOW)
    assert result.breakdown["geography"] == 0
    assert not result.disqualifiers


def test_a_national_footprint_matches_every_province():
    result = score_fit(_fit(tender_province="Limpopo", company_provinces=["national"]), now=NOW)
    assert result.breakdown["geography"] > 0


def test_a_tender_closing_inside_two_days_is_flagged_as_impractical():
    result = score_fit(_fit(closing_at=NOW + timedelta(hours=12)), now=NOW)
    assert any("under 48h" in g for g in result.gaps)
    assert result.breakdown["time_to_prepare"] == 0


def test_no_track_record_is_surfaced_as_the_weak_point():
    result = score_fit(_fit(past_wins_in_category=0), now=NOW)
    assert any("references" in g for g in result.gaps)


def test_score_never_exceeds_one_hundred():
    result = score_fit(_fit(past_wins_in_category=50), now=NOW)
    assert result.score <= 100


# ── Document checklist ──────────────────────────────────────────────────────


def test_construction_tenders_require_the_cidb_certificate():
    codes = [d["code"] for d in required_documents(is_construction=True, has_local_content=False)]
    assert "CIDB" in codes


def test_non_construction_tenders_do_not():
    codes = [d["code"] for d in required_documents(is_construction=False, has_local_content=False)]
    assert "CIDB" not in codes


def test_local_content_adds_sbd_6_2():
    codes = [d["code"] for d in required_documents(is_construction=False, has_local_content=True)]
    assert "SBD6.2" in codes


def test_blocking_documents_are_marked_so_the_workflow_can_gate_on_them():
    docs = required_documents(is_construction=True, has_local_content=False)
    blocking = {d["code"] for d in docs if d["blocking"]}
    assert {"CSD", "TCS", "SBD1", "SBD4"} <= blocking
