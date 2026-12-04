from datetime import date

import pytest

from procurement_core.schemas.bids import CitedTerm, Exclusion, LeadTime, PriceValidity, ScopeItem
from procurement_core.schemas.common import Evidence
from procurement_core.schemas.requirements import MeasurementBasis, Requirement, StatedValue
from procurement_core.validators import standards
from procurement_core.validators.commercial import (
    validate_exclusions,
    validate_price_validity,
    validate_term,
)
from procurement_core.validators.numeric import validate_numeric as numeric_decision
from procurement_core.validators.schedule import validate_need_by
from procurement_core.validators.standards import validate_standard
from procurement_core.validators.units import to_unit

EVIDENCE = Evidence(document_id="spec", page=1, quote="test fixture", verified=True)
DAY = date(2026, 12, 1)


def scalar(number, unit="kA", **basis):
    return StatedValue(
        value_min=number, value_max=number, unit=unit, basis=MeasurementBasis(**basis)
    )


def quoted(value):
    if value.value_text:
        return value.value_text
    low, high = value.value_min, value.value_max
    if low is not None and high is not None and low != high:
        return f"{low} to {high} {value.unit}"
    number = low if low is not None else high
    return f"{number} {value.unit}"


def validate_numeric(requirement, provided, **kwargs):
    kwargs.setdefault("provided_evidence", EVIDENCE.model_copy(update={"quote": quoted(provided)}))
    return numeric_decision(requirement, provided, **kwargs)


def requirement(value, comparator="minimum", **kwargs):
    fields = dict(
        requirement_id="req",
        spec_document_id="spec",
        kind="numeric",
        subject="rating",
        text="Required rating",
        value=value,
        comparator=comparator,
        evidence=EVIDENCE.model_copy(update={"quote": quoted(value)}),
        confidence=1,
        needs_human_review=False,
    )
    return Requirement(**(fields | kwargs))


@pytest.mark.parametrize(
    ("comparator", "minimum", "maximum", "offer", "outcome"),
    [
        ("minimum", 100, None, (100, 105), "pass"),
        ("minimum", 100, None, (99.9, 105), "insufficient_data"),
        ("minimum", 100, None, (None, 99), "fail"),
        ("minimum", 100, None, (None, 101), "insufficient_data"),
        ("maximum", None, 100, (95, 100), "pass"),
        ("maximum", None, 100, (95, 100.1), "insufficient_data"),
        ("maximum", None, 100, (101, None), "fail"),
        ("maximum", None, 100, (95, None), "insufficient_data"),
        ("range", 95, 105, (95, 105), "pass"),
        ("range", 95, 105, (94, 104), "insufficient_data"),
        ("range", 95, 105, (96, 106), "insufficient_data"),
        ("range", 95, 105, (100, None), "insufficient_data"),
        ("equal", 100, 100, (100, 100), "pass"),
        ("equal", 100, 100, (99.9, 99.9), "fail"),
        ("equal", 100, 101, (100, 100), "insufficient_data"),
    ],
)
def test_numeric_bounds(comparator, minimum, maximum, offer, outcome):
    spec = requirement(
        StatedValue(value_min=minimum, value_max=maximum, unit="kA"),
        comparator,
        tolerance_pct=5 if comparator != "equal" else None,
    )
    sub = StatedValue(value_min=offer[0], value_max=offer[1], unit="kA")
    assert validate_numeric(spec, sub, quantity_type="continuous_current").outcome == outcome


@pytest.mark.parametrize(
    ("text", "pct", "offered", "outcome"),
    [
        ("100 kA ±5%", 5, 95, "pass"),
        ("100 kA (5% tolerance)", 5, 95, "pass"),
        ("100 kA +/- 5%", 5, 105, "pass"),
        ("100 kA +/- 5%", 5, 105.01, "fail"),
        ("100 kA", 5, 95, "fail"),
        ("100 kA ±5%", 10, 92, "insufficient_data"),
    ],
)
def test_nominal_tolerance(text, pct, offered, outcome):
    req = requirement(scalar(100), "equal", text=text, tolerance_pct=pct)
    assert validate_numeric(req, scalar(offered), quantity_type="continuous_current").outcome == (
        outcome
    )


@pytest.mark.parametrize(
    ("quantity", "expected", "offered", "outcome", "reason"),
    [
        ("interrupting_current", {"voltage_v": 480}, {"voltage_v": 480}, "pass", "meets"),
        (
            "interrupting_current",
            {"voltage_v": 480},
            {"voltage_v": 600},
            "not_comparable",
            "voltage basis differs",
        ),
        (
            "interrupting_current",
            {"voltage_v": 480},
            {},
            "insufficient_data",
            "doesn't state the voltage basis",
        ),
        (
            "interrupting_current",
            {"current_type": "ac"},
            {"current_type": "dc"},
            "not_comparable",
            "AC/DC basis differs",
        ),
        (
            "short_time_withstand",
            {"duration_s": 1},
            {"duration_s": 0.5},
            "not_comparable",
            "duration basis differs",
        ),
        ("short_time_withstand", {"duration_s": 1}, {"duration_s": 1}, "pass", "meets"),
        ("short_time_withstand", {"duration_s": 1}, {}, "insufficient_data", "duration basis"),
        ("continuous_current", {}, {"current_type": "ac"}, "pass", "meets"),
        ("continuous_current", {}, {}, "pass", "basis not stated in either document"),
        (
            "continuous_current",
            {"current_type": "ac", "voltage_v": 480},
            {"current_type": "ac", "voltage_v": 600},
            "pass",
            "meets",
        ),
        ("unknown", {}, {}, "insufficient_data", "Unknown quantity type"),
    ],
)
def test_basis(quantity, expected, offered, outcome, reason):
    result = validate_numeric(
        requirement(scalar(65, **expected)), scalar(65, **offered), quantity_type=quantity
    )
    assert result.outcome == outcome
    assert reason in result.reason
    if quantity == "continuous_current" and offered:
        assert "AC/DC" not in result.reason


@pytest.mark.parametrize(
    ("offer", "outcome"),
    [
        (scalar(65, "kAIC"), "pass"),
        (scalar(65000, "A"), "pass"),
        (scalar(65, "kiloampere"), "pass"),
        (StatedValue(value_text="65,000 A"), "pass"),
        (StatedValue(value_text="65 kAIC"), "pass"),
        (scalar(64.9, "kA"), "fail"),
        (scalar(65, "V"), "not_comparable"),
        (scalar(65, "unrecognized"), "not_comparable"),
        (StatedValue(value_text="65,00 A"), "insufficient_data"),
        (scalar(65, None), "insufficient_data"),
    ],
)
def test_numeric_units(offer, outcome):
    req = requirement(scalar(65))
    assert validate_numeric(req, offer, quantity_type="interrupting_current").outcome == outcome


def test_unit_suffix_preserves_ac_and_dc():
    req = requirement(scalar(65, "kA AC"))
    result = validate_numeric(req, scalar(65000, "ADC"), quantity_type="interrupting_current")
    assert result.outcome == "not_comparable"
    assert to_unit(scalar(65, "kAAC"), "A").basis.current_type == "ac"


def test_quoted_current_type_survives_structured_unit_normalization():
    req = requirement(scalar(65, "kA AC"))
    sub = scalar(65).model_copy(update={"value_text": "65 kA DC"})
    assert validate_numeric(req, sub, quantity_type="interrupting_current").outcome == (
        "not_comparable"
    )


@pytest.mark.parametrize(
    ("clock", "start", "approval", "forecast", "outcome", "window"),
    [
        (
            "after_receipt_of_order",
            DAY,
            date(2026, 12, 7),
            date(2026, 12, 10),
            "pass",
            "2026-12-08 to 2026-12-15",
        ),
        (
            "after_approved_submittals",
            DAY,
            date(2026, 12, 7),
            date(2026, 12, 11),
            "insufficient_data",
            "forecast is inconsistent with stated lead time",
        ),
        (
            "after_approved_submittals",
            DAY,
            date(2026, 12, 7),
            date(2026, 12, 14),
            "fail",
            "2026-12-14 to 2026-12-21",
        ),
        (
            "after_approved_submittals",
            DAY,
            None,
            date(2026, 12, 10),
            "insufficient_data",
            "calendar dates unavailable",
        ),
        (
            "not_stated",
            DAY,
            DAY,
            date(2026, 12, 11),
            "insufficient_data",
            "no stated start milestone",
        ),
    ],
)
def test_schedule(clock, start, approval, forecast, outcome, window):
    lead = LeadTime(min_weeks=1, max_weeks=2, clock_start=clock, evidence=[EVIDENCE])
    result = validate_need_by(lead, date(2026, 12, 10), start, approval, forecast_date=forecast)
    assert result.outcome == outcome
    assert window in result.reason


@pytest.mark.parametrize(
    ("days", "expiry", "bid", "outcome"),
    [
        (10, None, DAY, "pass"),
        (9, None, DAY, "fail"),
        (10, None, None, "insufficient_data"),
        (None, date(2026, 12, 11), None, "pass"),
        (None, date(2026, 12, 10), None, "fail"),
        (10, date(2026, 12, 10), DAY, "insufficient_data"),
        (10, date(2026, 12, 11), DAY, "pass"),
    ],
)
def test_price_validity(days, expiry, bid, outcome):
    validity = PriceValidity(valid_days=days, valid_until=expiry, evidence=[EVIDENCE])
    assert validate_price_validity(validity, bid, date(2026, 12, 11)).outcome == outcome


@pytest.mark.parametrize(
    ("offered", "outcome"),
    [
        ("fob  factory", "pass"),
        ("FOB destination", "not_comparable"),
        ("FOB", "not_comparable"),
        (None, "insufficient_data"),
    ],
)
def test_freight(offered, outcome):
    cited = CitedTerm(text=offered, evidence=[EVIDENCE]) if offered else None
    assert validate_term("FOB factory", cited).outcome == outcome


@pytest.mark.parametrize(
    ("linked_id", "outcome"),
    [("freight", "fail"), ("other", "insufficient_data"), (None, "insufficient_data")],
)
def test_exclusions_require_a_scope_link(linked_id, outcome):
    item = ScopeItem(scope_item_id="freight", description="Freight")
    exclusion = Exclusion(
        description="Freight excluded", scope_item_id=linked_id, evidence=[EVIDENCE]
    )
    assert validate_exclusions(item, [exclusion]).outcome == outcome


@pytest.mark.parametrize(
    ("required", "offered", "outcome"),
    [
        (["TEST 123"], ["test  123"], "pass"),
        (["TEST 123"], ["TEST 123:2020"], "insufficient_data"),
        (["TEST 123"], ["TEST 124"], "insufficient_data"),
        (["TEST 123", "TEST 124"], ["TEST 123"], "insufficient_data"),
        (["TEST 123"], [], "insufficient_data"),
    ],
)
def test_standard_exact(required, offered, outcome):
    req = requirement(StatedValue(standards=required), None, kind="standard")
    assert validate_standard(req, StatedValue(standards=offered)).outcome == outcome


@pytest.mark.parametrize(
    ("needed", "offered", "outcome"),
    [
        ("A", "B", "pass"),
        ("B", "A", "insufficient_data"),
        ("A", "C", "insufficient_data"),
    ],
)
def test_standard_curated_direct_match_only(tmp_path, monkeypatch, needed, offered, outcome):
    registry = tmp_path / "standards.yaml"
    registry.write_text(
        "standards:\n"
        "  - {required: A, provided: B, source: Reviewed memo}\n"
        "  - {required: B, provided: C, source: Reviewed letter}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(standards, "_REGISTRY", registry)
    req = requirement(StatedValue(standards=[needed]), None, kind="standard")
    result = validate_standard(req, StatedValue(standards=[offered]))
    assert result.outcome == outcome
    if outcome == "pass":
        assert "Reviewed memo" in result.reason


def test_invalid_curated_entry_cannot_pass(tmp_path, monkeypatch):
    registry = tmp_path / "standards.yaml"
    registry.write_text("standards: [{required: X, provided: Y}]", encoding="utf-8")
    monkeypatch.setattr(standards, "_REGISTRY", registry)
    req = requirement(StatedValue(standards=["X"]), None, kind="standard")
    result = validate_standard(req, StatedValue(standards=["Y"]))
    assert result.outcome == "insufficient_data"
    assert "registry" in result.reason


def test_conversion_rounding_does_not_fail_at_boundary():
    req = requirement(scalar(0.3, "m"), "equal")
    result = validate_numeric(req, scalar(30, "cm"), quantity_type="basis_independent")
    assert result.outcome == "pass"


def test_same_unit_has_no_epsilon():
    req = requirement(scalar(100))
    result = validate_numeric(req, scalar(99.99999999999), quantity_type="continuous_current")
    assert result.outcome == "fail"


@pytest.mark.parametrize(
    ("field", "expected", "offered", "label"),
    [
        ("rating_term", "assembly SCCR", "short-time withstand", "rating type"),
        ("test_standard", "UL 1558", "UL 891", "test standard"),
        ("frequency_hz", 60, 50, "frequency"),
        ("other", "RMS", "peak", "measurement conditions"),
        ("other", "symmetrical", "asymmetrical", "measurement conditions"),
    ],
)
def test_rating_basis_mismatches(field, expected, offered, label):
    req = requirement(scalar(100, **{field: expected}))
    result = validate_numeric(
        req, scalar(100, **{field: offered}), quantity_type="short_circuit_current"
    )
    assert result.outcome == "not_comparable"
    assert label in result.reason


def test_duration_is_mandatory_for_short_time_withstand():
    req = requirement(scalar(65))
    result = validate_numeric(req, scalar(65), quantity_type="short_time_withstand")
    assert result.outcome == "insufficient_data"
    assert "duration" in result.reason


@pytest.mark.parametrize(
    ("spec_basis", "offer_basis", "outcome"),
    [
        ({}, {"voltage_v": 600, "frequency_hz": 60}, "not_comparable"),
        ({}, {"voltage_v": 480, "frequency_hz": 50}, "not_comparable"),
        ({}, {"voltage_v": 480}, "insufficient_data"),
        ({"voltage_v": 600, "frequency_hz": 50}, {"voltage_v": 600, "frequency_hz": 50}, "pass"),
    ],
)
def test_project_defaults_fill_only_omissions(spec_basis, offer_basis, outcome):
    result = validate_numeric(
        requirement(scalar(100, **spec_basis)),
        scalar(100, **offer_basis),
        quantity_type="short_circuit_current",
        project_defaults=MeasurementBasis(voltage_v=480, frequency_hz=60),
    )
    assert result.outcome == outcome


@pytest.mark.parametrize(
    ("text", "verified", "outcome"),
    [
        ("SCCR: 65 kA at 480 V", True, "insufficient_data"),
        ("SCCR: 100 kA at 480 V", False, "insufficient_data"),
        ("SCCR: 100,000 A at 480 V", True, "pass"),
        ("65 kA and 100 kA", True, "insufficient_data"),
        ("65–120 kA", True, "insufficient_data"),
    ],
)
def test_numeric_requires_matching_verified_quote(text, verified, outcome):
    req = requirement(scalar(100))
    offer = scalar(100).model_copy(update={"value_text": "100 kA"})
    evidence = EVIDENCE.model_copy(update={"quote": text, "verified": verified})
    result = validate_numeric(
        req, offer, quantity_type="continuous_current", provided_evidence=evidence
    )
    assert result.outcome == outcome
    if outcome == "insufficient_data":
        assert "extracted value does not match quoted text" in result.reason


def test_crossing_range_is_supported_but_indeterminate():
    req = requirement(scalar(100))
    offer = StatedValue(value_min=65, value_max=120, unit="kA", value_text="65–120 kA")
    result = validate_numeric(req, offer, quantity_type="short_circuit_current")
    assert result.outcome == "insufficient_data"
    assert "crosses" in result.reason


@pytest.mark.parametrize(
    "quote",
    [
        "Short-circuit current rating: 100000 rms symmetrical amperes",
        "short-circuit current rating of 100000 rms amperes symmetrical at 480 volts",
        "100,000 rms symmetrical amperes",
        "100 000 rms symmetrical amperes",
        "100kA rms symmetrical",
        "100 kA rms symmetrical",
        "100 kAIC rms symmetrical",
        "100,000 A rms symmetrical",
        "100 kA nominal rms symmetrical",
        "100 nominal rms symmetrical kA",
    ],
)
def test_real_rating_quote_formats(quote):
    basis = {"voltage_v": 480}
    req = requirement(scalar(100, **basis), evidence=EVIDENCE.model_copy(update={"quote": quote}))
    offered = scalar(100).model_copy(update={"value_text": "100 kA symmetrical rms at 480 volts"})
    result = validate_numeric(req, offered, quantity_type="short_circuit_current")
    assert result.outcome == "pass", result.reason


@pytest.mark.parametrize(
    "quote",
    [
        "100 V; short-circuit current rating of 65000 rms symmetrical amperes",
        "100 V nominal rms A",
        "100 kA / s",
        "100 nominal stated rms symmetrical kA",
    ],
)
def test_qualifiers_cannot_borrow_a_nearby_number_or_unit(quote):
    evidence = EVIDENCE.model_copy(update={"quote": quote})
    result = validate_numeric(
        requirement(scalar(100)),
        scalar(100),
        quantity_type="short_circuit_current",
        provided_evidence=evidence,
    )
    assert result.outcome == "insufficient_data"
    assert "extracted value does not match quoted text" in result.reason


@pytest.mark.parametrize(
    ("offer", "dimension"),
    [
        ("100 kA peak symmetrical at 480 volts", "measurement conditions"),
        ("100 kA rms asymmetrical at 480 volts", "measurement conditions"),
        ("100 kA rms symmetrical at 600 volts", "voltage"),
    ],
)
def test_verified_quotes_supply_the_measurement_basis(offer, dimension):
    spec = EVIDENCE.model_copy(update={"quote": "100000 rms amperes symmetrical at 480 volts"})
    evidence = EVIDENCE.model_copy(update={"quote": offer})
    result = validate_numeric(
        requirement(scalar(100), evidence=spec),
        scalar(100),
        quantity_type="short_circuit_current",
        provided_evidence=evidence,
    )
    assert result.outcome == "not_comparable"
    assert dimension in result.reason


def test_voltage_stated_only_in_submittal_needs_project_basis():
    offer = EVIDENCE.model_copy(update={"quote": "100 kA at 480 volts"})
    req = requirement(scalar(100))
    result = validate_numeric(
        req, scalar(100), quantity_type="short_circuit_current", provided_evidence=offer
    )
    assert result.outcome == "insufficient_data"
    assert "spec voltage basis not stated and no project defaults" in result.reason.lower()
    with_defaults = validate_numeric(
        req,
        scalar(100),
        quantity_type="short_circuit_current",
        provided_evidence=offer,
        project_defaults=MeasurementBasis(voltage_v=480),
    )
    assert with_defaults.outcome == "pass"


@pytest.mark.parametrize(
    "qualifier",
    ["up to", "less than", "not more than", "not exceeding", "maximum", "at most"],
)
@pytest.mark.parametrize(("number", "outcome"), [(65, "fail"), (120, "insufficient_data")])
def test_quoted_upper_limit_is_not_a_point_value(qualifier, number, outcome):
    evidence = EVIDENCE.model_copy(update={"quote": f"Rated {qualifier} {number} kA"})
    result = validate_numeric(
        requirement(scalar(100)),
        scalar(number),
        quantity_type="continuous_current",
        provided_evidence=evidence,
    )
    assert result.outcome == outcome, result.reason


@pytest.mark.parametrize(
    ("spec_quote", "offer_quote", "comparator", "outcome"),
    [
        ("100 kA", "not 100 kA", "minimum", "insufficient_data"),
        ("100 kA", "not at least 100 kA", "minimum", "insufficient_data"),
        ("100 kA", "less than 100 kA", "minimum", "fail"),
        ("100 kA", "at most 100 kA", "minimum", "insufficient_data"),
        ("100 kA", "not more than 100 kA", "maximum", "pass"),
        ("less than 100 kA", "100 kA", "maximum", "fail"),
        ("less than 100 kA", "less than 100 kA", "maximum", "pass"),
        ("maximum of 100 kA", "100 kA", "minimum", "insufficient_data"),
        ("not 100 kA", "100 kA", "minimum", "insufficient_data"),
    ],
)
def test_quoted_limit_direction_and_negation(spec_quote, offer_quote, comparator, outcome):
    req = requirement(
        scalar(100), comparator, evidence=EVIDENCE.model_copy(update={"quote": spec_quote})
    )
    result = validate_numeric(
        req,
        scalar(100),
        quantity_type="continuous_current",
        provided_evidence=EVIDENCE.model_copy(update={"quote": offer_quote}),
    )
    assert result.outcome == outcome, result.reason


@pytest.mark.parametrize(
    ("field", "vendor", "different", "quantity", "without_default"),
    [
        ("frequency_hz", 60, 50, "continuous_current", "pass"),
        ("current_type", "ac", "dc", "continuous_current", "pass"),
        (
            "rating_term",
            "assembly SCCR",
            "interrupting current",
            "short_circuit_current",
            "insufficient_data",
        ),
        ("duration_s", 0.5, 1, "short_time_withstand", "insufficient_data"),
    ],
)
def test_spec_silent_uses_project_basis(field, vendor, different, quantity, without_default):
    req = requirement(scalar(100))
    offer = scalar(100, **{field: vendor})
    for default, outcome in (
        (None, without_default),
        (MeasurementBasis(**{field: vendor}), "pass"),
        (MeasurementBasis(**{field: different}), "not_comparable"),
    ):
        result = validate_numeric(req, offer, quantity_type=quantity, project_defaults=default)
        assert result.outcome == outcome, result.reason
