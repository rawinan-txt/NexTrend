from pathlib import Path

import pytest

from nextrend.dashboard import features as ft

REGISTRY = Path(__file__).resolve().parents[1] / "config" / "feature_status.toml"

_DEMAND_OK = """
[features.product_demand_signals]
title = "Product demand signals"
status = "VALIDATED"
summary = "s"
evidence = "held-out human evaluation"
evidence_date = "2027-01-01"
[features.product_demand_signals.evaluation]
precision = {precision}
human_labelled = {human}
held_out = true
n_gold_positive = 25
n_predicted_positive = 22
n_exports = 4
"""


def _write(tmp_path, body):
    p = tmp_path / "f.toml"
    p.write_text(body, encoding="utf-8")
    return p


def test_shipped_registry_is_valid_and_honest():
    reg = ft.load_registry(REGISTRY)
    assert reg["interest_over_time"].status is ft.Status.VALIDATED
    assert reg["historical_stitching"].status is ft.Status.VALIDATED
    # M2 intent sign-off is incomplete: nothing demand-based may be validated or enabled
    assert reg["search_intent_labels"].status is ft.Status.EXPERIMENTAL
    for fid in ("product_demand_signals", "purchase_intent_ranking", "opportunity_score"):
        assert reg[fid].status in (ft.Status.UNAVAILABLE, ft.Status.EXPERIMENTAL)
    for fid in ("revenue_prediction", "sales_volume_estimate", "age_insights", "youtube", "tiktok"):
        assert reg[fid].status is ft.Status.UNAVAILABLE
    assert set(ft.REQUIRED_FEATURES) <= set(reg)


def test_validated_needs_dated_evidence(tmp_path):
    body = '[features.trend_statistics]\ntitle = "X"\nstatus = "VALIDATED"\nsummary = "s"\nevidence = ""\n'
    with pytest.raises(ft.RegistryError, match="evidence"):
        ft.load_registry(_write(tmp_path, body), require_all=False)


def test_unknown_status_rejected(tmp_path):
    body = '[features.trend_statistics]\ntitle = "X"\nstatus = "PASSED"\nsummary = "s"\n'
    with pytest.raises(ft.RegistryError, match="status"):
        ft.load_registry(_write(tmp_path, body), require_all=False)


def test_demand_feature_validated_only_with_meeting_held_out_human_evaluation(tmp_path):
    ok = _write(tmp_path, _DEMAND_OK.format(precision=0.91, human="true"))
    assert (
        ft.load_registry(ok, require_all=False)["product_demand_signals"].status
        is ft.Status.VALIDATED
    )
    with pytest.raises(ft.RegistryError, match=r"0\.90"):
        ft.load_registry(
            _write(tmp_path, _DEMAND_OK.format(precision=0.89, human="true")), require_all=False
        )
    with pytest.raises(ft.RegistryError, match="human"):
        ft.load_registry(
            _write(tmp_path, _DEMAND_OK.format(precision=0.95, human="false")), require_all=False
        )


def test_sales_and_revenue_can_never_be_enabled(tmp_path):
    body = '[features.sales_volume_estimate]\ntitle = "S"\nstatus = "EXPERIMENTAL"\nsummary = "s"\n'
    with pytest.raises(ft.RegistryError, match="UNAVAILABLE"):
        ft.load_registry(_write(tmp_path, body), require_all=False)


def test_missing_required_feature_rejected(tmp_path):
    body = '[features.trend_statistics]\ntitle = "X"\nstatus = "UNAVAILABLE"\nsummary = "s"\n'
    with pytest.raises(ft.RegistryError, match="missing"):
        ft.load_registry(_write(tmp_path, body))


def test_views_can_only_downgrade():
    reg = ft.load_registry(REGISTRY)
    f = reg["interest_over_time"]
    low = ft.downgrade(f, ft.Status.INSUFFICIENT_DATA, "fewer than 12 usable points")
    assert low.status is ft.Status.INSUFFICIENT_DATA and "fewer than 12" in low.summary
    exp = reg["search_intent_labels"]
    assert ft.downgrade(exp, ft.Status.VALIDATED, "tests pass").status is ft.Status.EXPERIMENTAL


def test_user_facing_labels():
    assert ft.Status.INSUFFICIENT_DATA.label == "Insufficient data"
    assert ft.Status.VALIDATED.label == "Validated"
    assert all(s.description for s in ft.Status)


@pytest.mark.parametrize("precision", ["nan", "inf", "5.0", '"0.95"', "true"])
def test_demand_precision_must_be_a_finite_number_in_range(tmp_path, precision):
    body = _DEMAND_OK.format(precision=precision, human="true")
    with pytest.raises(ft.RegistryError):
        ft.load_registry(_write(tmp_path, body), require_all=False)


def test_demand_counts_must_be_integers(tmp_path):
    body = _DEMAND_OK.format(precision=0.95, human="true").replace(
        "n_exports = 4", 'n_exports = "4"'
    )
    with pytest.raises(ft.RegistryError):
        ft.load_registry(_write(tmp_path, body), require_all=False)


@pytest.mark.parametrize(
    "body",
    [
        "[features.x\nstatus = 1",  # TOML syntax error
        '[features.interest_over_time]\nstatus = "VALIDATED"\nevidence = "e"\nevidence_date = "soon"',
        "[features]\ninterest_over_time = 3",  # not a table
        '[features.made_up_feature]\nstatus = "EXPERIMENTAL"',  # unknown id
        '[features.tiktok]\nstatus = "VALIDATED"\nevidence = "e"\nevidence_date = "2027-01-01"',
    ],
)
def test_malformed_or_out_of_policy_registry_raises_registry_error(tmp_path, body):
    with pytest.raises(ft.RegistryError):
        ft.load_registry(_write(tmp_path, body), require_all=False)
