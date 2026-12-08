from datetime import date, datetime

import pytest

from nextrend.collectors.youtube.quota import QuotaBudgetExceeded, QuotaLedger, pacific_day


def _ledger(db, units=100, search=5, model="separate_bucket"):
    return QuotaLedger(db, unit_budget=units, search_budget=search, search_model=model)


def test_quota_day_follows_pacific_midnight():
    # 07:00 UTC on Dec 5 is 23:00 PST on Dec 4.
    assert pacific_day(datetime(2026, 12, 5, 7, 0)) == date(2026, 12, 4)
    assert pacific_day(datetime(2026, 12, 5, 9, 0)) == date(2026, 12, 5)


def test_search_uses_separate_call_bucket_by_default(db):
    led = _ledger(db)
    led.charge("search.list")
    assert led.used("search_calls") == 1
    assert led.used("units") == 0


def test_legacy_model_charges_100_units_for_search(db):
    led = _ledger(db, units=500, model="units_100")
    led.charge("search.list")
    assert led.used("units") == 100
    assert led.used("search_calls") == 0


def test_list_endpoints_cost_one_unit(db):
    led = _ledger(db)
    for ep in ("videos.list", "channels.list", "commentThreads.list"):
        led.charge(ep)
    assert led.used("units") == 3


def test_budget_exhaustion_blocks_before_request_and_records_nothing(db):
    led = _ledger(db, search=1)
    led.charge("search.list")
    with pytest.raises(QuotaBudgetExceeded, match="search_calls"):
        led.charge("search.list")
    assert led.used("search_calls") == 1


def test_check_does_not_charge(db):
    led = _ledger(db, units=2)
    led.check("videos.list", times=2)
    assert led.used("units") == 0
    with pytest.raises(QuotaBudgetExceeded):
        led.check("videos.list", times=3)


def test_unknown_endpoint_is_refused(db):
    with pytest.raises(ValueError):
        _ledger(db).charge("videos.insert")


def test_usage_is_persisted_across_ledger_instances(db):
    _ledger(db).charge("videos.list")
    assert _ledger(db).used("units") == 1
